"""Shell words into the arguments a tool's own JSON schema declares (#875)."""
from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

TRUE, FALSE = {"true", "yes", "on", "1"}, {"false", "no", "off", "0"}


class UsageError(ValueError):
    """The words do not fit the tool. Nothing was run."""


def types(schema: dict) -> set[str]:
    """The JSON types a parameter takes (``Optional[X]`` is an ``anyOf``)."""
    options = schema.get("anyOf") or [schema]
    found = {t for o in options for t in ([o["type"]] if isinstance(o.get("type"), str)
                                          else o.get("type", []))}
    return found or {"object" if "$ref" in json.dumps(schema) else "any"}


def label(schema: dict) -> str:
    """What ``help`` prints for a parameter's value."""
    if schema.get("enum"):
        return "|".join(map(str, schema["enum"]))
    kinds = types(schema) - {"null"}
    names = {"string": "TEXT", "integer": "INT", "number": "NUMBER", "boolean": "true|false",
             "array": "LIST", "object": "JSON", "any": "JSON"}
    return " or ".join(sorted({names.get(k, k) for k in kinds}))


def _parts(raw: str, schema: dict) -> list[Any]:
    """``a,b,c`` as a list. Where the tool declares no type for the items, numbers become
    numbers; else the text goes to the schema as it is."""
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    options = schema.get("anyOf") or [schema]
    if any(o.get("type") == "array" and o.get("items") for o in options):
        return parts
    try:
        numbers = [json.loads(part) for part in parts]
    except ValueError:
        return parts
    return numbers if all(isinstance(n, int | float) for n in numbers) else parts


def _structured(flag: str, raw: str, schema: dict) -> Any:
    """A JSON value, from the word itself or from ``@file``. A plain word for a list
    is a list of the comma-separated parts."""
    kinds = types(schema)
    if raw.startswith("@"):
        path = Path(raw[1:])
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            msg = f"--{flag}: cannot read {path}: {exc.strerror}"
            raise UsageError(msg) from exc
        plain = False
    else:
        plain = raw.lstrip()[:1] not in ("{", "[", '"')
    try:
        value = json.loads(raw)
    except ValueError as exc:
        if plain and "string" in kinds:
            return raw
        if plain and "array" in kinds:
            return _parts(raw, schema)
        msg = f"--{flag} takes JSON, or @file.json: {exc}"
        raise UsageError(msg) from exc
    if not plain or value is None:
        return value
    if "string" in kinds and not kinds & {"integer", "number"}:
        return raw                          # a part number of digits only is text
    return _parts(raw, schema) if "array" in kinds else value


def convert(flag: str, raw: str, schema: dict) -> Any:
    """One word as the type the schema wants."""
    kinds = types(schema)
    if kinds & {"array", "object", "any"}:
        return _structured(flag, raw, schema)
    word = raw.strip().lower()
    if "null" in kinds and word in ("null", "none"):
        return None
    if "boolean" in kinds and word in TRUE | FALSE and not (kinds & {"integer", "number"}):
        return word in TRUE
    for kind, make in (("integer", int), ("number", float)):
        if kind in kinds:
            try:
                return make(raw)
            except ValueError:
                continue
    if "string" in kinds:
        return raw
    msg = f"--{flag} takes {label(schema)}, got {raw!r}"
    raise UsageError(msg)


def _flag(word: str, props: dict, older: dict[str, str]) -> tuple[str, str | None]:
    """``--out-dir=x`` -> ``("out_dir", "x")``; an unknown flag names the closest ones. A
    name in ``older`` is as good as the one it stands for."""
    name, eq, value = word[2:].partition("=")
    key = name.replace("-", "_")
    if key in props or key in older:
        return key, value if eq else None
    plain = key.removeprefix("no_")
    if plain != key and not eq and plain in props and "boolean" in types(props[plain]):
        return plain, "false"
    near = list(dict.fromkeys(older.get(n, n) for n in difflib.get_close_matches(
        key, [*props, *older], 3, 0.5)))
    hint = f" Closest: {', '.join('--' + n for n in near)}." if near else ""
    msg = f"no flag --{name}.{hint}"
    raise UsageError(msg)


def _next_value(key: str, words: list[str], schema: dict) -> str:
    """The word after ``--key``. A boolean may stand alone and then means true; one that can
    also be a text or JSON takes the word after it."""
    kinds = types(schema)
    follows = words[0] if words else None
    alone = follows is None or (follows.startswith("--") and len(follows) > 2)
    if "boolean" in kinds:
        more = bool(kinds & {"string", "object", "array"})
        if not alone and (more or follows.lower() in TRUE | FALSE):
            return words.pop(0)
        return "true"
    if alone:
        msg = f"--{key} needs a value ({label(schema)})"
        raise UsageError(msg)
    return words.pop(0)


def parse(words: list[str], schema: dict, older: dict[str, str] | None = None) -> dict[str, Any]:
    """The tool's arguments. Words without a flag fill the required ones in order; a
    list flag may be repeated. ``older``: ``{older name: published name}`` the tool also
    takes; the result has published names only."""
    older = older or {}
    named: dict[str, str] = {}
    props = schema.get("properties", {})
    free = list(schema.get("required", [])) or list(props)[:1]
    todo, out = list(words), {}
    while todo:
        word = todo.pop(0)
        if word.startswith("--") and len(word) > 2:
            flag, raw = _flag(word, props, older)
            key = older.get(flag, flag)
            if raw is None:
                raw = _next_value(flag, todo, props[key])
        else:
            flag = key = next((k for k in free if k not in out), "")
            raw = word
            if not key:
                msg = f"{word!r} has no flag, and every required argument is given"
                raise UsageError(msg)
        value = convert(flag, raw, props[key])
        if named.setdefault(key, flag) != flag and out[key] != value:
            msg = f"--{named[key]} and --{flag} are one argument; give --{key} only"
            raise UsageError(msg)
        both = isinstance(out.get(key), list) and isinstance(value, list)
        out[key] = out[key] + value if both else value
    missing = [k for k in schema.get("required", []) if k not in out]
    if missing:
        msg = f"missing: {', '.join(missing)}"
        raise UsageError(msg)
    return out
