"""What ngspice ignored in a deck it ran without an error (#586).

ngspice accepts three things that change what was simulated and says little or
nothing about them; each used to come back as ``ok: true``:

* **Two different definitions of one name.** Of two ``.subckt CORE`` the first
  is kept and the other ignored, with one warning line in the log; of two
  ``.model`` cards likewise, with none. A vendor library that brings its own
  ``CORE`` then runs with another vendor's. Two *equal* definitions (one
  library included twice) are harmless and pass, and so does a name nothing in
  the circuit reaches. ``.param`` and ``.func`` are not compared: there the
  last one wins, which is how a corner file overrides a deck.
* **A ``directives`` override nothing uses**, when the definition it was meant
  to replace is used, inside another ``.subckt``.
* **A parameter the generic op-amp does not have** (``SR=``, ``GBW=``) on an
  instance line.
* **A swapped-in subcircuit whose ports do not fit the line**: extra nodes are
  dropped, and ports in another order are wired crosswise.

:func:`audit_run` and :func:`check_swapped_ports` read the finished deck and
the files it includes, and return the faults as messages. A name defined inside
a ``.subckt`` is local to it, so it is not compared.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from silkroute.analysis import spice_deck_edit
from silkroute.analysis.spice_models import list_subckts
from silkroute.analysis.spice_opamp_standin import OVERRIDE_SUFFIX, is_stand_in
from silkroute.core.component_values import ngspice_reading

_INCLUDES = (".include", ".inc", ".lib")
_REDEFINED = re.compile(r"redefinition of \.subckt\s+([^\s,]+)", re.IGNORECASE)
#: A whole number with its scale factor; ``1a`` or ``5v`` may be a node name.
_NUMBER = re.compile(r"(?<![\w.])(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?"
                     r"(?:meg|mil|[tgkmunpf])?(?![\w.])")
_HEADER_PARAM = re.compile(r"([A-Za-z_]\w*)\s*=")


@dataclass(frozen=True)
class Definition:
    """One top-level ``.subckt`` or ``.model``."""

    kind: str
    name: str           # as written
    text: str           # the definition, normalised for comparison
    header: str         # the defining line
    file: Path
    line: int

    @property
    def where(self) -> str:
        return f"{self.file}:{self.line}"


def _logical_lines(text: str) -> Iterator[tuple[int, str]]:
    """``(first physical line, text)`` with ``+`` lines joined; blank lines,
    comments and ``.control`` blocks left out."""
    held: tuple[int, str] | None = None
    control = False
    for n, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"\s*;.*$|\s+\$\s.*$", "", raw).strip()
        low = line.lower()
        if low.startswith(".control"):
            control = True
        elif low.startswith(".endc"):
            control = False
        elif line and line[0] != "*" and not control:
            if line[0] == "+" and held:
                held = (held[0], f"{held[1]} {line[1:].strip()}")
            else:
                if held:
                    yield held
                held = (n, line)
    if held:
        yield held


def _included(operand: str, base: Path) -> Path | None:
    """The file ngspice reads: beside the including file, else from the cwd."""
    path = Path(operand.strip("\"'")).expanduser()
    return next((c for c in (base / path, Path.cwd() / path) if c.is_file()), None)


def _words(text: str) -> set[str]:
    """Every name ``text`` may refer to, lower case: whole fields, and the
    identifiers inside expressions."""
    low = text.lower()
    return set(re.split(r"[\s=(){},'\"]+", low)) | set(re.findall(r"\w+", low))


@dataclass
class _Walk:
    found: list[Definition] = field(default_factory=list)
    seen: dict[tuple[Path, str | None], list[Definition]] = field(default_factory=dict)
    loose: list[str] = field(default_factory=list)      # the lines that define nothing

    def used(self) -> set[str]:
        """The names the circuit reaches, through every definition on the way.
        A node that happens to share a name counts: rather too many."""
        by_name: dict[str, list[Definition]] = {}
        for d in self.found:
            for name in _call_names(d):
                by_name.setdefault(name, []).append(d)
        reached = _words("\n".join(self.loose))
        todo = list(reached)
        while todo:
            for d in by_name.pop(todo.pop(), []):
                new = _words(d.text) - reached
                reached |= new
                todo += new
        return reached

    def read(self, path: Path, section: str | None = None, depth: int = 0) -> None:
        """Collect the definitions of one file, or of one ``.lib`` section of it."""
        path = path.resolve()
        key = (path, section)
        if key in self.seen:            # included again: the same ones again
            self.found += self.seen[key]
            return
        self.seen[key] = []
        try:
            text = path.read_text(errors="replace")
        except OSError:
            return
        before = len(self.found)
        self._scan(text, path, section, depth)
        self.seen[key] = self.found[before:]

    def _scan(self, text: str, path: Path, section: str | None, depth: int) -> None:
        sectioned = re.search(r"^\s*\.endl\b", text, re.IGNORECASE | re.MULTILINE)
        inside: str | None = None      # the .lib section this line lies in
        nested = branches = 0
        body: list[str] = []
        start = (0, "")
        for n, line in _logical_lines(text):
            if depth == 0 and n == 1:
                continue                # the title line of a deck
            card, *rest = line.split()
            card = card.lower()
            if card == ".lib" and sectioned and len(rest) == 1 and not nested:
                inside = rest[0].lower()
            elif card == ".endl":
                inside = None
            elif inside != section:
                continue
            elif card == ".subckt":
                if not nested:
                    start, body = (n, line), []
                nested += 1
                body.append(line)
            elif nested:
                body.append(line if card != ".ends" else card)
                if card == ".ends":
                    nested -= 1
                    if not nested and branches:
                        self.loose += body
                    elif not nested and _subckt_name(start[1]):
                        self._add(".subckt", _subckt_name(start[1]), "\n".join(body),
                                  start, path)
            elif card in (".if", ".endif"):
                branches += 1 if card == ".if" else -1
            elif branches:              # an .if picks one of its branches
                self.loose.append(line)
            else:
                self._card(card, rest, (n, line), path, depth)

    def _card(self, card: str, rest: list[str], at: tuple[int, str],
              path: Path, depth: int) -> None:
        line = at[1]
        if card in _INCLUDES and rest:
            m = re.match(r"\S+\s+(\"[^\"]+\"|'[^']+'|\S+)\s*(\S+)?", line)
            target = _included(m.group(1), path.parent)
            if target is not None:
                section = (m.group(2) or "").lower() if card == ".lib" else ""
                self.read(target, section or None, depth + 1)
        elif card == ".model" and rest:
            self._add(card, rest[0], line, at, path)
        else:
            self.loose.append(line)

    def _add(self, kind: str, name: str, text: str, at: tuple[int, str],
             path: Path) -> None:
        self.found.append(Definition(kind, name, _normalized(text), at[1], path, at[0]))


def _call_names(d: Definition) -> set[str]:
    """The names a line can call ``d`` by: its own, and ``nch`` for one bin
    ``nch.1`` of a MOS model."""
    name = d.name.lower()
    return {name, re.sub(r"\.\d+$", "", name)}


def _normalized(text: str) -> str:
    """``text`` as it is compared: one case, one spacing, a number by its value
    (``1n`` and ``1e-9``), and a ``.model`` card without the outer brackets of
    its parameter list, which ngspice does not need."""
    text = re.sub(r"^(\.model\b[^({]*)\((.*)\)\s*$", r"\1 \2", text.lower())
    text = _NUMBER.sub(lambda m: f"{ngspice_reading(m.group()):.12g}", text)
    return re.sub(r" ?([=(){},]) ?", r"\1", re.sub(r"[^\S\n]+", " ", text)).strip()


def _subckt_name(subckt_line: str) -> str:
    """The name on a ``.subckt`` line (``""`` when it has none)."""
    return next(iter(subckt_line.split()[1:]), "")


def _walk(deck: Path | str) -> _Walk:
    walk = _Walk()
    walk.read(Path(deck))
    return walk


def definitions(deck: Path | str) -> list[Definition]:
    """Every top-level definition of ``deck`` and the files it includes, in the
    order ngspice reads them."""
    return _walk(deck).found


def _unused_overrides(walk: _Walk, used: set[str]) -> list[str]:
    """The caller redefined a subckt, and the deck's own was simulated."""
    out = []
    for new in walk.found:
        name = new.name.lower()
        base = name.removesuffix(OVERRIDE_SUFFIX)
        if base not in used or base == name or any(
                name in _words(d.text) for d in walk.found if d is not new) or (
                name in _words("\n".join(walk.loose))):
            continue
        old = next((d for d in walk.found if d.name.lower() == base), None)
        if old is not None and old.text != new.text.replace(name, base):
            out.append(
                f"the directive .subckt {base} changes nothing: {base} is used only "
                f"inside other subckts, which keep the definition at {old.where}. "
                f"Paste the subckt that uses it into the directives as well, or "
                f"edit a copy of the library")
    return out


def _advice(first: Definition, other: Definition) -> str:
    if first.file != other.file:
        return (f"One model would run with the other's internals: simulate the two "
                f"models in separate runs, or rename {first.name} in a copy of one "
                f"library")
    generic = (". A generic model (Dgen, Qnpn, ...) is in the deck because `models` "
               "asks for it: leave it out there to use your own")
    return "Delete or rename one of them" + (generic if first.kind == ".model" else "")


def _redefinitions(walk: _Walk, log: str) -> list[str]:
    groups: dict[tuple[str, str], list[Definition]] = {}
    for d in walk.found:
        groups.setdefault((d.kind, d.name.lower()), []).append(d)
    # ngspice keeps the first; one that differs from it matters
    clashes = [(group[0], other) for group in groups.values()
               if (other := next((d for d in group if d.text != group[0].text), None))]
    overrides = any(d.name.lower().endswith(OVERRIDE_SUFFIX) for d in walk.found)
    used = walk.used() if clashes or overrides else set()
    out = _unused_overrides(walk, used) if overrides else []
    out += [f"{first.kind} {first.name} has two different definitions, "
            f"{first.where} and {other.where}; ngspice keeps the first and "
            f"ignores the other. {_advice(first, other)}"
            for first, other in clashes if _call_names(first) & used]
    explained = {name for (kind, name), group in groups.items()
                 if kind == ".subckt" and len(group) > 1}
    out += [f"ngspice ignored a second definition of .subckt {name}; which one "
            f"was simulated depends on the order in the deck, so no value is "
            f"reported"
            for name in sorted({m.lower() for m in _REDEFINED.findall(log)} - explained)]
    return out


def _unknown_parameters(deck: Path, defs: list[Definition]) -> list[str]:
    declared: dict[str, list[str]] = {}
    for d in defs:
        if d.kind == ".subckt" and is_stand_in(d.name):
            declared.setdefault(d.name.lower(), _HEADER_PARAM.findall(d.header))
    out = []
    for line in spice_deck_edit.fold_x_lines(deck.read_text()).splitlines()[1:]:
        if line.lstrip()[:1].upper() != "X":
            continue
        tokens = spice_deck_edit.x_tokens(line)
        slot = spice_deck_edit.model_slot(tokens)
        known = declared.get(tokens[slot].lower()) if slot else None
        if known is None:
            continue
        # ``m`` is ngspice's own instance multiplier
        allowed = {k.lower() for k in known} | {"m"}
        given = [t.split("=", 1)[0] for t in tokens if "=" in t]
        unknown = [k for k in given if k.lower() not in allowed]
        if unknown:
            out.append(
                f"{tokens[0]}: the generic op-amp {tokens[slot]} has no parameter "
                f"{', '.join(unknown)} (it has {', '.join(known)}), and ngspice "
                f"ignores one it does not know. Its GBW is GAIN x POLE; it models "
                f"no slew rate, for that use a vendor model")
    return out


def audit_run(deck: Path | str, log: str) -> list[str]:
    """The faults in a deck ngspice ran, as error messages (see the module
    docstring); ``log`` is what ngspice printed."""
    deck = Path(deck)
    walk = _walk(deck)
    return _redefinitions(walk, log) + _unknown_parameters(deck, walk.found)


# --- ports of a swapped-in model ----------------------------------------------


def _ports(deck: str, wanted: str) -> list[str] | None:
    """Port names of ``.subckt wanted`` as ``deck`` defines it, or ``None``; a
    ``directives`` override of it is the one that runs."""
    found = {d.name.lower(): d.header for d in reversed(definitions(deck))
             if d.kind == ".subckt"}
    low = wanted.lower()
    header = found.get(low + OVERRIDE_SUFFIX) or found.get(low)
    return list_subckts(header)[0]["ports"] if header else None


def _port_fault(value: str, ports: list[str], nodes: int, base: str,
                base_ports: list[str] | None) -> str | None:
    if len(ports) != nodes:
        return (f"{value} has {len(ports)} ports {ports} but the instance line has "
                f"{nodes} nodes; ngspice would run it with the wrong wiring")
    if base_ports is None:
        return None
    low, base_low = ([p.lower() for p in x] for x in (ports, base_ports))
    if low != base_low and sorted(low) == sorted(base_low):
        return (f"{value} has its ports in the order {ports}, {base} has "
                f"{base_ports}; a sweep swaps only the name, so {value} would be "
                f"wired crosswise. Run it on its own with a models entry that "
                f"maps 'nodes'")
    return None


def check_swapped_ports(points: list[dict], failures: list[dict],
                        original: tuple[str, int]) -> list[str]:
    """Move each point whose subcircuit does not fit the instance line from
    ``points`` to ``failures``, and say so on one that failed already; return a
    warning for each point whose port names differ from the original's, where
    the order cannot be checked by name.

    ``original`` is the ``(model, node count)`` the base netlist had. Its port
    order is the reference; when no deck defines it, the first point's is, and
    a warning says so."""
    base, nodes = original
    notes: list[str] = []
    base_ports: list[str] | None = None
    ran: list[tuple[dict, list[str]]] = []
    for p in [*points, *failures]:
        cir = p.get("result", {}).get("artifacts", {}).get("cir")
        if cir is None:
            continue
        base_ports = base_ports or _ports(cir, base)
        if (ports := _ports(cir, str(p["value"]))) is not None:
            ran.append((p, ports))
    if base_ports is None and ran:
        notes.append(f"no point defines {base}, the model the netlist names, so the port "
                     f"orders were compared only with each other. Check that "
                     f"{ran[0][1]} is the order of the nodes on the instance line, "
                     f"or add {base} to the values, with its definition")
        base, base_ports = str(ran[0][0]["value"]), ran[0][1]
    for p, ports in ran:
        value = str(p["value"])
        fault = _port_fault(value, ports, nodes, base, base_ports)
        if fault and p in points:
            points.remove(p)
            failures.append({k: v for k, v in p.items() if k != "result"}
                            | {"error": fault})
        elif fault:
            p["error"] = fault
        elif [x.lower() for x in ports] != [x.lower() for x in base_ports or ports]:
            notes.append(f"{value} names its ports {ports} and {base} {base_ports}; "
                         f"the nodes were kept in their order, so check that the "
                         f"two pin orders mean the same")
    return notes


__all__ = ["Definition", "audit_run", "check_swapped_ports", "definitions"]
