"""SR-1862 — unit-aware refs in the spec ``draw`` field.

A multi-unit part (the SR-229 per-unit form) is placed as one body per unit, and
the pipeline keys each body by its placement alias ``<ref>#u<unit>`` (SR-1038).
``draw`` entries are resolved against those keys, so until this pass the only
spelling that worked was the alias: ``"anchor": "U1#u2.7"``. A caller who wrote
the pin the way the netlist does — ``"U1.7"`` — got ``'U1' is not a part in the
spec`` (5 declines on the SR-1810 bench).

Both spellings are accepted now. This pass rewrites the real ref to the alias
BEFORE any ``draw`` consumer reads the entry:

* ``"REF.PIN"`` (``anchor``, ``to``, both sides of ``align``'s ``pin:A.n=B.m``)
  → the unit that OWNS the pin (``catalog.pin_unit``; a unit-0 common pin goes
  to the lowest placed unit, the same rule the net nodes follow).
* a bare ``REF`` (``place`` / ``relative_to``) → the unit named by that entry's
  own ``align`` pin on the same ref. With no such pin there is no unit to mean,
  and the entry is declined with the per-unit refs spelled out.

A spec with no multi-unit group, or one that already uses aliases, is returned
as the same list object — byte-identical.
"""
from __future__ import annotations

from ._util import _lib_id

_CHAIN_PART_KEYS = ("series", "shunt_down", "shunt_up")


class _Units:
    """real ref → {unit: alias}, plus the pin → owning-alias lookup."""

    def __init__(self, mu_alias: dict, parts: dict, catalog) -> None:
        self.by_ref: dict[str, dict[int, str]] = {}
        self.lib: dict[str, str] = {}
        for alias, real in mu_alias.items():
            part = parts.get(alias)
            if part is None:
                continue
            self.by_ref.setdefault(real, {})[int(getattr(part, "unit", 1) or 1)] = alias
            self.lib[real] = _lib_id(part)
        self.catalog = catalog
        self.parts = parts

    def is_bare(self, ref) -> bool:
        """A real multi-unit ref that is not itself a part key."""
        return isinstance(ref, str) and ref in self.by_ref and ref not in self.parts

    def owner(self, ref: str, pad: str) -> str | None:
        units = self.by_ref[ref]
        try:
            if pad not in {str(n) for n in self.catalog.pin_numbers(self.lib[ref])}:
                return None       # no such pin — the consumer declines it by name
            u = int(self.catalog.pin_unit(self.lib[ref], pad))
        except Exception:
            return None
        return units.get(u or min(units))

    def pin(self, token):
        """``"REF.PIN"`` → ``"ALIAS.PIN"``; anything else comes back unchanged."""
        if not isinstance(token, str) or "." not in token:
            return token
        ref, pad = (t.strip() for t in token.rsplit(".", 1))
        if not self.is_bare(ref) or not pad:
            return token
        alias = self.owner(ref, pad)
        return f"{alias}.{pad}" if alias else token

    def spelled(self, ref: str) -> str:
        return ", ".join(repr(a) for _u, a in sorted(self.by_ref[ref].items()))


def _align(u: _Units, value):
    """``"pin:A.n=B.m"`` with both pin tokens resolved; ``(new, aliases)``."""
    if not isinstance(value, str) or not value.startswith("pin:") or "=" not in value:
        return value, {}
    left, right = value[4:].split("=", 1)
    named: dict[str, str] = {}
    out = []
    for tok in (left, right):
        new = u.pin(tok)
        if new != tok:
            named[tok.rsplit(".", 1)[0].strip()] = new.rsplit(".", 1)[0]
        out.append(new)
    return "pin:" + "=".join(out), named


def _chain(u: _Units, steps):
    if not isinstance(steps, (list, tuple)):
        return steps
    out, changed = [], False
    for step in steps:
        new = step
        if isinstance(step, dict):
            if "to" in step and u.pin(step["to"]) != step["to"]:
                new = {**new, "to": u.pin(step["to"])}
            if isinstance(step.get("branch"), (list, tuple)):
                subs = [_chain(u, sub) for sub in step["branch"]]
                if any(a is not b for a, b in zip(subs, step["branch"], strict=True)):
                    new = {**new, "branch": subs}
        changed |= new is not step
        out.append(new)
    return out if changed else steps


def _entry(u: _Units, entry):
    if not isinstance(entry, dict):
        return entry
    new = entry
    if "anchor" in entry and u.pin(entry["anchor"]) != entry["anchor"]:
        new = {**new, "anchor": u.pin(entry["anchor"])}
    if "chain" in entry:
        chain = _chain(u, entry["chain"])
        if chain is not entry["chain"]:
            new = {**new, "chain": chain}
    named: dict[str, str] = {}
    if "align" in entry:
        align, named = _align(u, entry["align"])
        if align != entry["align"]:
            new = {**new, "align": align}
    for key in ("place", "relative_to"):
        ref = entry.get(key)
        if not u.is_bare(ref):
            continue
        if ref in named:
            new = {**new, key: named[ref]}
        elif "_declined" not in new:
            new = {**new, "_declined": (
                f"{key!r} {ref!r} is a multi-unit part placed one body per unit — "
                f"name the unit ({u.spelled(ref)}), or 'align' on one of its pins "
                f"(\"{ref}.<pin>\" resolves to the unit that owns the pin)")}
    return new


def resolve_draw_unit_refs(draw, mu_alias: dict, parts: dict, catalog):
    """Return ``draw`` with real multi-unit refs rewritten to placement aliases.

    ``mu_alias`` is ``_expand_multi_unit_instances``'s ``alias → real ref`` map
    and ``parts`` the alias-keyed part table. The SAME object comes back when
    nothing needed rewriting.
    """
    if not mu_alias or not isinstance(draw, list):
        return draw
    u = _Units(mu_alias, parts, catalog)
    out = [_entry(u, e) for e in draw]
    return out if any(a is not b for a, b in zip(out, draw, strict=True)) else draw
