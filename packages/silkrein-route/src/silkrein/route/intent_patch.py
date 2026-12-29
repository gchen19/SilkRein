"""A change to a routing intent, as a JSON merge patch (#143)."""
from __future__ import annotations

import copy

from .intent import validate_intent

#: The intent's lists of named items; a patch changes them by name.
NAMED = ("net_classes", "diff_pairs", "length_match", "corridors", "keepouts")


def merge(target, patch):
    """RFC 7396 JSON merge patch: objects merge, ``null`` deletes, anything else replaces."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    out = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = merge(out.get(key), value)
    return out


def _merge_named(items: list, patch) -> list:
    """Change a list of named items by name. ``patch`` is ``{name: change or null}``, or a list
    of items: one with a known name changes that item, any other is added."""
    out = [copy.deepcopy(i) for i in items or []]
    changes = patch.items() if isinstance(patch, dict) else [
        (i.get("name") if isinstance(i, dict) else None, i) for i in patch]
    for name, change in changes:
        at = next((k for k, i in enumerate(out)
                   if name and isinstance(i, dict) and i.get("name") == name), None)
        if change is None:
            out = [i for k, i in enumerate(out) if k != at]
        elif at is not None:
            out[at] = merge(out[at], change)
        else:
            out.append(merge({"name": name} if name else {}, change))
    return out


def patch_intent(intent: dict, patch: dict) -> dict:
    """``intent`` with ``patch`` applied (:func:`merge`; named lists by name)."""
    named = {k: v for k, v in patch.items() if k in NAMED and isinstance(v, (dict, list))}
    out = merge(intent, {k: v for k, v in patch.items() if k not in named})
    for key, change in named.items():
        out[key] = _merge_named(out.get(key) or [], change)
    return out


def ran_with(record: dict) -> dict:
    """The run settings a route had: the intent's, else the tool's arguments."""
    return {**(record.get("route_args") or {}), "engine": record.get("engine_ran"),
            **((record.get("intent") or {}).get("dials") or {})}


def changes_nothing(record: dict, patch: dict) -> bool:
    """``patch`` asks for what the route of ``record`` (:mod:`.run_record`) already ran with,
    whether that came from its intent or from the tool's arguments."""
    intent = record.get("intent") or {}
    after, was = validate_intent(patch_intent(intent, patch))[0], validate_intent(intent)[0]
    if after and was and after.to_dict() == was.to_dict():
        return True
    if set(patch) != {"dials"}:
        return False
    ran = ran_with(record)
    return all(ran.get(k) == v for k, v in patch["dials"].items())
