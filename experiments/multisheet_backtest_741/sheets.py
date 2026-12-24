"""What a ``.kicad_sch`` file says about its place in a hierarchy, read from the text (#741).

No KiCad needed: a small S-expression reader. :func:`file_facts` is what ``scan.py`` keeps per
row; :func:`parse` gives the tree for the measures of ``measure.py``.
"""
from __future__ import annotations

import re

_TOKEN = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+')


def parse(text: str) -> list:
    """The file as nested lists; strings keep no quotes. A file that does not close is cut."""
    stack: list[list] = [[]]
    for m in _TOKEN.finditer(text):
        t = m.group(0)
        if t == "(":
            stack.append([])
        elif t == ")":
            if len(stack) > 1:
                done = stack.pop()
                stack[-1].append(done)
        elif t[0] == '"':
            stack[-1].append(t[1:-1].replace('\\"', '"').replace("\\\\", "\\"))
        else:
            stack[-1].append(t)
    while len(stack) > 1:
        done = stack.pop()
        stack[-1].append(done)
    return stack[0]


def kids(node: list, head: str) -> list[list]:
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == head]


def kid(node: list, head: str):
    found = kids(node, head)
    return found[0] if found else None


def prop(node: list, *names: str) -> str | None:
    for p in kids(node, "property"):
        if len(p) > 2 and p[1] in names:
            return p[2]
    return None


def root_of(text: str) -> list | None:
    tree = parse(text)
    for c in tree:
        if isinstance(c, list) and c and c[0] == "kicad_sch":
            return c
    return None


def _uuid(node) -> str | None:
    u = kid(node, "uuid")
    return u[1] if u and len(u) > 1 else None


def sheet_blocks(sch: list) -> list[dict]:
    """The ``(sheet …)`` blocks of a file: uuid, name, file, pins, and the instance paths it
    records (KiCad 7+)."""
    out = []
    for s in kids(sch, "sheet"):
        paths = [p[1] for inst in kids(s, "instances") for proj in kids(inst, "project")
                 for p in kids(proj, "path") if len(p) > 1]
        out.append({"uuid": _uuid(s), "name": prop(s, "Sheetname", "Sheet name"),
                    "file": prop(s, "Sheetfile", "Sheet file"),
                    "pins": [[p[1], p[2] if len(p) > 2 and isinstance(p[2], str) else None]
                             for p in kids(s, "pin") if len(p) > 1],
                    "paths": paths})
    return out


def symbols(sch: list) -> list[dict]:
    """Placed symbols: lib_id, uuid, reference, unit, instance paths (KiCad 7+)."""
    out = []
    for s in kids(sch, "symbol"):
        lib = kid(s, "lib_id")
        unit = kid(s, "unit")
        paths = [[p[1], (kid(p, "reference") or [None, None])[1]]
                 for inst in kids(s, "instances") for proj in kids(inst, "project")
                 for p in kids(proj, "path") if len(p) > 1]
        out.append({"lib_id": lib[1] if lib and len(lib) > 1 else "",
                    "uuid": _uuid(s), "ref": prop(s, "Reference"),
                    "unit": int(unit[1]) if unit and len(unit) > 1 and unit[1].isdigit() else 1,
                    "paths": paths})
    return out


def is_power(lib_id: str, ref: str | None) -> bool:
    return lib_id.lower().startswith("power:") or (ref or "").startswith("#")


def file_facts(text: str) -> dict:
    """Per row, no text: KiCad version, the file's uuid, its sheet blocks, its symbol uuids and
    instance-path prefixes, and the KiCad 6 root tables."""
    stripped = text.lstrip()
    if not stripped.startswith("(kicad_sch"):
        return {"kicad6plus": False}
    sch = root_of(text)
    if sch is None:
        return {"kicad6plus": True, "readable": False}
    ver = kid(sch, "version")
    syms = symbols(sch)
    # KiCad 7+: a symbol's instance path is the SHEET path it stands on (root uuid, then the
    # sheet blocks' uuids); a sheet block's is the path of the sheet that holds it.
    prefixes = sorted({p for s in syms for p, _r in s["paths"]}
                      | {p for b in sheet_blocks(sch) for p in b["paths"]})
    sym_inst = [p[1] for t in kids(sch, "symbol_instances") for p in kids(t, "path")
                if len(p) > 1]
    sheet_inst = [p[1] for t in kids(sch, "sheet_instances") for p in kids(t, "path")
                  if len(p) > 1]
    return {"kicad6plus": True, "readable": True,
            "version": int(ver[1]) if ver and len(ver) > 1 and ver[1].isdigit() else None,
            "uuid": _uuid(sch),
            "sheets": [{k: b[k] for k in ("uuid", "name", "file")} | {"n_pins": len(b["pins"])}
                       for b in sheet_blocks(sch)],
            "sheet_pin_names": [sorted({p[0] for p in b["pins"]}) for b in sheet_blocks(sch)],
            "hier_label_names": sorted({k[1] for k in kids(sch, "hierarchical_label")
                                        if len(k) > 1}),
            "n_symbols": sum(not is_power(s["lib_id"], s["ref"]) for s in syms),
            "symbol_uuids": sorted({s["uuid"] for s in syms if s["uuid"]}),
            "instance_prefixes": prefixes,
            "symbol_instances": sym_inst,
            "sheet_instances": sheet_inst}
