"""Editing a netlist between two simulations, and where each run keeps its files.

An A/B comparison runs the same circuit with one thing changed. Three ways that
went wrong without a word (#586) are closed here:

* :func:`rewrite_component_value` puts a new value on ONE device line. The
  fourth field is the value on an R / L / C / V / I / K line and the model on a
  D line, but it is a *node* on an ``X`` line: the subcircuit name there is the
  last field before the parameters. A device whose line has neither (Q, M, J,
  E, G ...) is refused.
* :func:`new_run_dir` gives every call its own folder, so candidate B's deck
  and log do not replace candidate A's.
* :func:`pin_includes` keeps a ``.include ../x.lib`` pointing at the file it
  always pointed at, now that the deck lies one folder deeper.

:func:`fold_x_lines` brings every ``X`` line to one physical line first, so a
model name or a parameter on a ``+`` line is seen by whatever reads it next.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, NoReturn

from silkroute.core import component_values

#: Devices whose fourth field is the thing a sweep replaces.
_FOURTH_FIELD = "RLCVIKD"
#: Devices whose swept field is a model name: written as given, never read as
#: a number (a part called ``2N`` is not two nano).
_MODEL_DEVICES = "XD"

_TOKEN = re.compile(r"""(?:\{[^}]*\}|"[^"]*"|'[^']*'|[^\s{}"'])+""")
_INLINE_COMMENT = re.compile(r"\s*;.*$|\s+(?:\$|//)\s.*$")
_INCLUDE = re.compile(
    r"^(\s*\.(?:include|inc|lib)\s+)(\"[^\"]+\"|'[^']+'|\S+)",
    re.IGNORECASE | re.MULTILINE)


def refuse(message: str) -> NoReturn:
    """Raise the request-refused error (``ValueError``: the tools report it as
    ``error_type: "input"``)."""
    raise ValueError(message)


# --- reading X lines ----------------------------------------------------------


def x_tokens(line: str) -> list[str]:
    """The fields of an instance line; a ``{...}`` or quoted expression with
    spaces in it is one field."""
    return _TOKEN.findall(line)


def model_slot(tokens: list[str]) -> int | None:
    """Index of the subcircuit name: the last field before the parameters."""
    slots = [j for j, t in enumerate(tokens[1:], 1)
             if "=" not in t and t.lower() != "params:"]
    return slots[-1] if slots else None


def _levels(lines: list[str]) -> list[int | None]:
    """Per line, how many ``.subckt`` it lies inside; ``None`` in ``.control``,
    for a card, and for the first line: ngspice always reads that as the title,
    even when it says ``R1 R2 divider``."""
    out: list[int | None] = [None] * bool(lines)
    depth, control = 0, False
    for raw in lines[1:]:
        low = raw.strip().lower()
        if low.startswith(".control"):
            control = True
        elif low.startswith(".endc"):
            control = False
        elif low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth = max(0, depth - 1)
        out.append(None if control or low[:1] in (".", "") else depth)
    return out


def fold_x_lines(netlist: str) -> str:
    """``netlist`` with each ``X`` line joined with its ``+`` lines, its inline
    comment dropped and ``GAIN = 5`` written ``GAIN=5``. Every other line is
    untouched."""
    lines = netlist.split("\n")
    levels = _levels(lines)
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if levels[i - 1] is None or line.lstrip()[:1].upper() != "X":
            out.append(line)
            continue
        joined = _INLINE_COMMENT.sub("", line)
        comments: list[str] = []
        j = i
        while j < len(lines) and lines[j].lstrip()[:1] in ("+", "*"):
            if lines[j].lstrip()[0] == "*":
                comments.append(lines[j])
            else:
                joined += " " + _INLINE_COMMENT.sub("", lines[j]).lstrip()[1:].strip()
                out += comments
                comments = []
                i = j + 1
            j += 1
        out.append(re.sub(r"\s*=\s*", "=", joined))
    return "\n".join(out)


def find_device(lines: list[str], names: list[str], *,
                top_only: bool = False) -> int | None:
    """Index of the device line named by the first of ``names`` that has one;
    a top-level line wins over one inside a ``.subckt``, and ``top_only``
    looks at no other."""
    levels = _levels(lines)
    for name in names:
        hits = [(lvl, i) for i, lvl in enumerate(levels)
                if lvl is not None and not (top_only and lvl)
                and lines[i].split()[0].upper() == name.upper()]
        if hits:
            return min(hits)[1]
    return None


def rename_inner_models(text: str, mapping: dict[str, str]
                        ) -> tuple[str, dict[str, list[str]]]:
    """Point the ``X`` lines *inside* the ``.subckt`` bodies of ``text`` (a
    piece of a deck, no title line) whose model is a key of ``mapping``, lower
    case, at its value. Returns the text and ``{old name: [refs]}``."""
    lines = fold_x_lines("\n" + text).split("\n")
    hit: dict[str, list[str]] = {}
    for i, level in enumerate(_levels(lines)):
        if not level or lines[i].lstrip()[0] not in "xX":
            continue
        tokens = x_tokens(lines[i])
        slot = model_slot(tokens)
        old = tokens[slot].lower() if slot else ""
        if old in mapping:
            hit.setdefault(old, []).append(tokens[0])
            tokens[slot] = mapping[old]
            lines[i] = " ".join(tokens)
    return "\n".join(lines[1:]), hit


def instance_refs(lines: list[str]) -> list[str]:
    """The names of the top-level ``X`` lines."""
    return [ln.split()[0] for ln, lvl in zip(lines, _levels(lines), strict=True)
            if lvl == 0 and ln.lstrip()[0] in "xX"]


# --- one new value on one line ------------------------------------------------


def _swept_line(netlist: str, ref: str) -> tuple[list[str], int]:
    lines = fold_x_lines(netlist).split("\n")
    at = find_device(lines, [ref, f"X{ref}"])
    if at is None:
        refuse(f"component {ref!r} not found in netlist")
    return lines, at


def swept_model(netlist: str, ref: str) -> tuple[str, int] | None:
    """``(model name, node count)`` when ``ref`` is a line whose swept field is
    a model (``X``, ``D``), else ``None``."""
    lines, at = _swept_line(netlist, ref)
    tokens = x_tokens(lines[at])
    letter = tokens[0][0].upper()
    if letter not in _MODEL_DEVICES:
        return None
    slot = model_slot(tokens) if letter == "X" else 3
    if slot is None or slot >= len(tokens):
        refuse(f"{lines[at].strip()!r} names no model")
    return tokens[slot], slot - 1


def rewrite_component_value(netlist: str, ref: str, new_value: Any) -> str:
    """Replace one device's value, or its model name, in a SPICE netlist.

    ``new_value`` follows the schematic convention and is written as
    unambiguous SPICE (``"1M"`` -> ``1Meg``, ``"4k7"`` -> ``4.7k``, SR-2615); a
    string that is not a readable magnitude is written verbatim, and so is
    every model name.

    ``ref`` is the name on the line, any case; ``U1`` also finds ``XU1``, the
    name KiCad writes. On an ``X`` line the subcircuit name is replaced and the
    nodes and parameters stay (#586); on R / L / C / V / I / K the fourth
    field, the value; on D the fourth field, the model. Raises ``ValueError``
    when the ref is not in the netlist, so a mistyped sweep fails once instead
    of running the base netlist N times, and for a device whose line this does
    not know how to rewrite.
    """
    lines, at = _swept_line(netlist, ref)
    line = lines[at]
    stripped = line.lstrip()
    leading = line[: len(line) - len(stripped)]
    letter = stripped[0].upper()
    if letter == "X":
        tokens = x_tokens(stripped)
        slot = model_slot(tokens)
        name = str(new_value).strip()
        if slot is None:
            refuse(f"{stripped!r} names no subcircuit")
        if not re.fullmatch(r"[^\s={}\"']+", name):
            refuse(f"{tokens[0]} is a subcircuit instance: a swept value must "
                    f"be a subcircuit name, got {new_value!r}")
        tokens[slot] = name
        lines[at] = leading + " ".join(tokens)
        return "\n".join(lines)
    m = component_values.DEVICE_LINE.match(stripped)
    if letter not in _FOURTH_FIELD or m is None:
        refuse(f"cannot sweep {stripped!r}: on this line the fourth field is "
                f"not a value. R / L / C, V / I, K (coupling), D (model name) and "
                f"X (subcircuit name) lines can be swept; for anything else run "
                f"one simulation per variant")
    if letter in "RLC" and _value_follows(letter, m.group("value"), m.group("rest")):
        refuse(f"cannot sweep {stripped!r}: {m.group('value')} is a model name and "
                f"the value comes after it, where ngspice would keep it. Write the "
                f"value before the model name, or run one simulation per variant")
    token = (str(new_value) if letter in _MODEL_DEVICES
             else component_values.spice_token(new_value)[0])
    lines[at] = (f"{leading}{m.group('ref')} {m.group('n1')} {m.group('n2')} "
                 f"{token}{m.group('rest')}")
    return "\n".join(lines)


def _value_follows(letter: str, field: str, rest: str) -> bool:
    """Is the fourth field of an R / L / C line a model name with the value
    after it (``R1 a b RM 1k``)? A lone name is a placeholder value (KiCad's
    default ``R``) or a model that carries the value; replacing either works."""
    if re.match(rf"[-+.\d{{'\"]|{letter}=", field, re.IGNORECASE):
        return False
    return any("=" not in t or t.upper().startswith(f"{letter}=")
               for t in x_tokens(_INLINE_COMMENT.sub("", rest)))


def note_sweep_values(report: dict, ref: str, values: list) -> None:
    """Record, in the sweep's value report, how each swept value was written
    to the netlist: a respelling that changed its meaning, or a string that
    could not be read and went through verbatim."""
    for v in values:
        token, cv = component_values.spice_token(v)
        if cv is None:
            if isinstance(v, str):
                report["unparsed"].append({"ref": ref, "value": v, "sweep": True})
        elif component_values.reading_differs(v, cv.value):
            report["normalized"].append(
                {"ref": ref, "from": v, "to": token, "value": cv.value,
                 "ngspice_alone": component_values.ngspice_reading(v),
                 "by": "kicad_mcp", "sweep": True})


def same_part(a: str, b: str) -> bool:
    """``U1`` and ``XU1`` name the same part (KiCad adds the X)."""
    a, b = a.upper(), b.upper()
    return a in (b, f"X{b}") or b == f"X{a}"


def models_for_point(models: list, ref: str, swept: list, netlist: str) -> list:
    """The ``models`` entries one point of a model sweep runs with.

    ``netlist`` is the point's deck, ``directives`` included. An entry for one
    of the ``swept`` models (the candidates and the one the source names) is
    left out when no ``X`` line there instantiates it: its library may share
    helper names with this point's candidate. An entry with
    ``nodes`` brings a line of its own and stays, but one for the swept part
    would write that line over the swept one at every point, so it is refused."""
    lines = fold_x_lines(netlist).split("\n")
    used = {tokens[slot].lower()
            for ln, level in zip(lines, _levels(lines), strict=True)
            if level is not None and ln.lstrip()[0] in "xX"
            and (slot := model_slot(tokens := x_tokens(ln)))}
    unused = {str(v).strip().lower() for v in swept} - used
    out = []
    for entry in models:
        if isinstance(entry, dict):
            if entry.get("nodes") is None:
                if str(entry.get("subckt") or "").lower() in unused:
                    continue
            elif same_part(ref, str(entry.get("ref") or "")):
                refuse(f"the models entry for {entry.get('mpn')!r} rewires "
                       f"{entry['ref']} with its own subcircuit, so sweeping the model "
                       f"of {ref} would simulate that one at every point; drop "
                       f"'ref' and 'nodes' from the entry and name its 'subckt'")
        out.append(entry)
    return out


# --- run folders --------------------------------------------------------------


def new_run_dir(parent: Path, stem: str) -> Path:
    """Create and return ``parent/<stem>-NNN``, a folder no other call has.

    The path goes into ngspice commands (``wrdata <path>``), which have no way
    to quote a space, comma, ``$`` or bracket, so those become ``_`` here.
    ``mkdir`` is the test-and-set, so two processes never share one. Nothing
    deletes the folders: they are what a result's ``artifacts`` point at."""
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem) or "run"
    parent.mkdir(parents=True, exist_ok=True)
    taken = [int(m.group(1)) for p in parent.iterdir()
             if (m := re.fullmatch(re.escape(stem) + r"-(\d+)", p.name))]
    n = max(taken, default=0) + 1
    while True:
        run_dir = parent / f"{stem}-{n:03d}"
        try:
            run_dir.mkdir()
        except FileExistsError:
            n += 1
        else:
            return run_dir


def point_dir(root: Path, value: Any, used: set[str]) -> Path:
    """A folder under ``root`` for one sweep point, distinct for every point
    (``-1`` and ``1`` both read ``v_1``)."""
    base = "v_" + (re.sub(r"\W+", "_", str(value)).strip("_") or "v")
    name, n = base, 1
    while name.lower() in used:
        n += 1
        name = f"{base}__{n}"
    used.add(name.lower())
    path = root / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def pin_includes(text: str, base: Path) -> str:
    """Write a relative ``.include`` / ``.lib`` operand that names a file seen
    from ``base`` as its absolute path; leave every other line alone."""
    def _sub(m: re.Match) -> str:
        operand = m.group(2).strip("\"'")
        path = Path(operand).expanduser()
        if path.is_absolute():
            return m.group(0)
        path = (base / path).resolve()
        return f'{m.group(1)}"{path}"' if path.is_file() else m.group(0)
    return _INCLUDE.sub(_sub, text)


__all__ = [
    "find_device",
    "fold_x_lines",
    "instance_refs",
    "model_slot",
    "models_for_point",
    "new_run_dir",
    "note_sweep_values",
    "pin_includes",
    "point_dir",
    "refuse",
    "rename_inner_models",
    "rewrite_component_value",
    "same_part",
    "swept_model",
    "x_tokens",
]
