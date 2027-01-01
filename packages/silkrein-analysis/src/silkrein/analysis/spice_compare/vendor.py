"""#596 — a vendor's library on the bench: what is let in, and how it is connected.

A vendor file is untrusted. The deck guard already refuses a deck that runs a program; here a
library must also be *only* a library: definitions, no control block, no second file, and no
part or analysis of its own at the top level, which would run beside the bench and change every
figure without a word.
"""
from __future__ import annotations

import re

from silkrein.analysis.spice_deck_guard import SpiceDeckRefused
from silkrein.analysis.spice_models import (
    _DECLARED_FIDELITY,
    _entry_fidelity,
    fetch_vendor_model,
)

from .request import check_keys, number, refuse, text

_NET = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,30}|0")
_REF = re.compile(r"[RCL][A-Za-z0-9_]{1,20}")
_SUBCKT = re.compile(r"[^\s,;(){}\[\]`'\"$=]{1,80}")
_KEYS = ("lib_path", "url", "subckt", "nodes", "parts", "manufacturer", "fidelity")
_VALUE = {"R": "value_ohm", "C": "value_f", "L": "value_h"}
#: Cards that define something and do nothing on their own.
_DEFINES = (".model", ".param", ".parameter", ".params", ".func", ".subckt", ".ends", ".end",
            ".title")
#: What a line may start with to read or run something from inside a library.
_REACHES = (".include", ".inc", ".lib", ".libinclude", ".osdi", ".control", ".csparam",
            ".shell", ".system")
MOST_PARTS = 30


def library_faults(body: str) -> list[str]:
    """Why ``body`` may not go on the bench; empty when it may."""
    out: list[str] = []
    depth = 0
    for n, raw in enumerate(body.splitlines(), 1):
        line = raw.strip()
        low = line.lower()
        if n == 1 and low.startswith("*ng_script"):
            return ["line 1 makes it an ngspice script"]
        if not line or line[0] in "*;#$":
            continue
        more = line[0] == "+"
        card = low.split(None, 1)[0]
        if "`" in line:
            out.append(f"line {n} has a backquote")
        elif card.startswith(_REACHES):
            out.append(f"line {n} ({card:.20}) reads or runs something outside the library")
        elif re.search(r"\b(?:input_|state_)?file\s*=", low):
            out.append(f"line {n} names a file")
        elif depth == 0 and not more and not card.startswith(_DEFINES):
            out.append(f"line {n} ({card:.20}) is outside any .subckt and would change the bench")
        if card.startswith(".subckt"):
            depth += 1
        elif card == ".ends":
            depth = max(depth - 1, 0)
        if len(out) >= 5:
            break
    return out


def _nodes(raw, nets: tuple[str, ...], where: str) -> dict[str, str]:
    if not isinstance(raw, dict) or not raw:
        refuse(f"{where}: model.nodes maps each port of the subcircuit to a net "
               f"({', '.join(nets)}, or one of your own)")
    out = {}
    for port, net in raw.items():
        if not isinstance(net, str) or not _NET.fullmatch(net):
            refuse(f"{where}: port {str(port)!r:.40} goes to {net!r:.40}; a net is a letter "
                   "followed by letters, digits or _")
        out[text(port, "port", where)] = net
    return out


def _parts(raw, where: str) -> list[tuple[str, str, str, float]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MOST_PARTS:
        refuse(f"{where}: model.parts is a list of up to {MOST_PARTS} R, C and L")
    out, seen = [], set()
    for part in raw:
        if not isinstance(part, dict):
            refuse(f"{where}: each of model.parts is a dict")
        ref = str(part.get("ref", ""))
        if not _REF.fullmatch(ref) or ref.upper() in seen:
            refuse(f"{where}: model.parts needs its own ref of R, C or L and a number, "
                   f"not {ref!r:.40}")
        seen.add(ref.upper())
        key = _VALUE[ref[0].upper()]
        check_keys(part, ("ref", "nets", key), f"{where} part {ref}")
        nets = part.get("nets")
        if not isinstance(nets, list) or len(nets) != 2 or not all(
                isinstance(n, str) and _NET.fullmatch(n) for n in nets):
            refuse(f"{where}: part {ref} needs two nets")
        value = number(part.get(key), key, f"{where} part {ref}")
        if value <= 0:
            refuse(f"{where}: part {ref} needs a {key} above 0")
        out.append((ref, nets[0], nets[1], value))
    return out


def read_model(raw: dict, nets: tuple[str, ...], where: str) -> dict:
    """The checked ``model`` of a candidate that brings a model file. Its ``fidelity`` is the
    caller's word, else ``user_supplied`` for a ``lib_path`` and, for a ``url``, ``vendor`` or
    ``unverified`` by its host, as in ``spice_simulate``."""
    check_keys(raw, _KEYS, f"{where} model")
    if (raw.get("lib_path") is None) == (raw.get("url") is None):
        refuse(f"{where}: model takes lib_path or url, one of them")
    said = raw.get("fidelity")
    if said is not None and said not in _DECLARED_FIDELITY:
        refuse(f"{where}: model.fidelity {said!r:.60} is not one of "
               f"{', '.join(_DECLARED_FIDELITY)}")
    nodes = _nodes(raw.get("nodes"), nets, where)
    parts = _parts(raw.get("parts"), where)
    subckt = raw.get("subckt")
    if subckt is not None and not _SUBCKT.fullmatch(str(subckt)):
        refuse(f"{where}: model.subckt {subckt!r:.60} is not a subcircuit name")
    known = {n.upper() for n in nets} | {"0"}
    ends = [n.upper() for n in nodes.values()] + [n.upper() for p in parts for n in p[1:3]]
    for net in sorted(set(ends) - known):
        if ends.count(net) == 1 and not net.startswith("NC"):
            refuse(f"{where}: net {net} has one end only. The bench has {', '.join(nets)}; "
                   "call a pin that is meant to float NC…")
    return {"lib_path": raw.get("lib_path"), "url": raw.get("url"), "subckt": subckt,
            "manufacturer": raw.get("manufacturer"), "nodes": nodes, "parts": parts,
            "fidelity": _entry_fidelity(raw),
            "floating": sorted(n for n in set(ends) - known if n.startswith("NC"))}


def admit(mpn: str, model: dict) -> tuple[dict | None, str | None, dict]:
    """``(models entry for the simulator, None, which file it is)``, or ``(None, why not,
    {})``."""
    if model["lib_path"] is None and not str(model["url"]).lower().startswith(
            ("http://", "https://")):
        return None, "model.url must be an http or https address", {}
    try:
        got = fetch_vendor_model(mpn, lib_path=model["lib_path"], url=model["url"],
                                 manufacturer=model["manufacturer"])
    except (OSError, ValueError, SpiceDeckRefused) as exc:
        return None, str(exc), {}
    if not got["ok"]:
        return None, got["error"], {}
    with open(got["path"], encoding="utf-8", errors="replace") as f:
        faults = library_faults(f.read())
    if faults:
        return None, "the library is not only a library: " + "; ".join(faults), {}
    entry = {"mpn": mpn, "lib_path": got["path"], "ref": "U1", "add": True,
             "nodes": dict(model["nodes"]), "manufacturer": model["manufacturer"]}
    if model["subckt"]:
        entry["subckt"] = model["subckt"]
    return entry, None, {"origin": got["origin"], "sha256": got["sha256"]}


__all__ = ["admit", "library_faults", "read_model"]
