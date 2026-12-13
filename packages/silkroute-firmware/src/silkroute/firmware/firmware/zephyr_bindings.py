"""SR-2675 — which properties a Zephyr devicetree binding REQUIRES, read from
the binding YAML in the workspace (``dts/bindings/**.yaml``).

``edtlib`` refuses a build when an enabled node lacks a property its binding
marks ``required: true`` — and it reports one at a time. So the skeleton
asks the binding up front, for every node it enables, and says per property
where the value comes from. The YAML is read the way edtlib reads it, as far
as ``required`` is concerned:

* ``include:`` — a file name, a list of them, or ``{name, property-allowlist,
  property-blocklist, child-binding: {…}}`` entries — is merged UNDER the
  including binding, recursively;
* a property is required when the binding or anything it includes says so
  (edtlib forbids an includer from turning ``required`` back off);
* ``child-binding:`` describes the node's children (an ADC's ``channel@n``).

A compatible with more than one binding (``on-bus:`` variants) uses the one
without ``on-bus``; the result names the file. Workspace code is not
imported — this reads YAML only.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

__all__ = ["Requirement", "binding_for", "requirement"]

_COMPAT = re.compile(r'^compatible:\s*"([^"]+)"', re.MULTILINE)
_ON_BUS = re.compile(r"^on-bus:", re.MULTILINE)


@lru_cache(maxsize=8)
def _index(bindings_dir: str) -> tuple[dict[str, str], dict[str, list[tuple[bool, str]]]]:
    """``(file name → path, compatible → [(has on-bus, path)])``."""
    names: dict[str, str] = {}
    compats: dict[str, list[tuple[bool, str]]] = {}
    for p in sorted(Path(bindings_dir).rglob("*.yaml")):
        names.setdefault(p.name, str(p))
        text = p.read_text(encoding="utf-8", errors="replace")
        m = _COMPAT.search(text)
        if m:
            compats.setdefault(m.group(1), []).append((bool(_ON_BUS.search(text)), str(p)))
    return names, compats


def _merge(into: dict, sub: dict) -> None:
    """Merge ``sub`` (an included binding) under ``into``: what ``into``
    says wins, except that ``required: true`` anywhere stays true."""
    for k, v in sub.items():
        if k not in into:
            into[k] = v
        elif isinstance(into[k], dict) and isinstance(v, dict):
            _merge(into[k], v)
        elif k == "required":
            into[k] = bool(into[k]) or bool(v)


def _filter(raw: dict, allow: list | None, block: list | None) -> dict:
    props = raw.get("properties") or {}
    if allow is not None:
        props = {k: v for k, v in props.items() if k in allow}
    if block is not None:
        props = {k: v for k, v in props.items() if k not in block}
    return {**raw, "properties": props}


def _load(path: str, names: dict[str, str], depth: int = 0) -> dict:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8", errors="replace")) or {}
    return _resolve(raw, names, depth)


def _resolve(raw: dict, names: dict[str, str], depth: int) -> dict:
    raw = dict(raw)
    inc = raw.pop("include", None)
    entries = [inc] if isinstance(inc, (str, dict)) else list(inc or [])
    if depth > 20:
        return raw
    for e in entries:
        spec = {"name": e} if isinstance(e, str) else dict(e)
        path = names.get(spec.get("name", ""))
        if path is None:
            continue
        sub = _filter(_load(path, names, depth + 1), spec.get("property-allowlist"),
                      spec.get("property-blocklist"))
        child = spec.get("child-binding")
        if isinstance(child, dict) and isinstance(sub.get("child-binding"), dict):
            sub["child-binding"] = _filter(sub["child-binding"],
                                           child.get("property-allowlist"),
                                           child.get("property-blocklist"))
        _merge(raw, sub)
    if isinstance(raw.get("child-binding"), dict):
        raw["child-binding"] = _resolve(raw["child-binding"], names, depth + 1)
    return raw


class Requirement(dict):
    """``{compatible, binding, required, child_required, properties}``."""


def binding_for(bindings_dir: Path, compatibles: list[str]) -> tuple[str, str] | None:
    """``(compatible, binding path)`` for the first compatible that has a
    binding, as edtlib picks it."""
    _names, compats = _index(str(bindings_dir))
    for c in compatibles:
        hits = compats.get(c)
        if hits:
            plain = [p for bus, p in hits if not bus]
            return c, (plain or [p for _b, p in hits])[0]
    return None


@lru_cache(maxsize=256)
def _requirement(bindings_dir: str, compatible: str, path: str) -> Requirement:
    names, _ = _index(bindings_dir)
    merged = _load(path, names)
    props = merged.get("properties") or {}
    child = merged.get("child-binding") or {}
    cprops = child.get("properties") or {}
    return Requirement(
        compatible=compatible, binding=path,
        required=sorted(k for k, v in props.items() if isinstance(v, dict) and v.get("required")),
        child_required=sorted(k for k, v in cprops.items()
                              if isinstance(v, dict) and v.get("required")),
        properties=props, child_properties=cprops)


def requirement(bindings_dir: Path, compatibles: list[str]) -> Requirement | None:
    """What the binding of a node with these compatibles requires, or
    ``None`` when no binding in the workspace matches."""
    hit = binding_for(bindings_dir, compatibles)
    if hit is None:
        return None
    return _requirement(str(bindings_dir), hit[0], hit[1])
