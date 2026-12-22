"""#465 — ``export_pin_map(format="c_header")``: one ``#define`` block per
net-named MCU pin, grouped by peripheral.

For every signal pin on a named net, ``<REF>_<NET>_PIN`` (the pin number in
its port, or the flat GPIO number) and, where the family has ports,
``<REF>_<NET>_PORT`` (``'A'`` / ``0``) and ``_PORT_INDEX``; Nordic parts also
get ``_GPIO_NUM`` (``32*port+pin``, what ``NRF_GPIO_PIN_MAP`` gives). A pin
whose name carries no port/pin gets ``_PKG_PIN`` (the package pin) only. The
comment above each block names the package pin, the symbol pin name, the
full net and how its peripheral was settled (:mod:`pin_groups`). Nothing is
written for a pin on an auto-named ``Net-(…)`` net; the header lists them.

No vendor HAL name (``GPIOA``, ``GPIO_PIN_9``) is used: the header compiles
on its own, in any C99 compiler, and maps onto a HAL in one line. The
identifiers are the net's own name, upper-cased to ``[A-Z0-9_]``, so the
reference prefix keeps them clear of a HAL's own macros.

:func:`compile_check` compiles the header with the C compiler on ``PATH``
(``cc``, ``gcc``, ``clang``) and reports ``ran: false`` with the reason when
there is none — never a silent pass.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from silkroute.firmware.firmware.pin_groups import leaf

__all__ = ["SYNTAX_ONLY", "c_header", "c_ident", "compile_check"]

#: What a passing compile check shows — and what it does not (#505).
SYNTAX_ONLY = ("syntax only: the text compiles; it does not check that any port, "
               "pin or peripheral is right for the part")

_GROUP_TITLES = {"derived": ("settled by the pin's function table / net name, as the "
                             "Zephyr skeleton"),
                 "named": "as the net name says; NOT checked against the pin's functions",
                 "gpio": "net names no peripheral"}


def c_ident(text: str) -> str:
    """``'BQ25622_I2C_SCL'`` → itself; ``'+3V3 EN'`` → ``'_3V3_EN'``…; always
    a valid C identifier body (upper case, ``[A-Z0-9_]``)."""
    s = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper()
    return s or "NET"


def _com(text: str) -> str:
    return str(text).replace("*/", "* /").replace("/*", "/ *")


def _guard(stem: str) -> str:
    g = c_ident(stem) + "_PIN_MAP_H"
    return g if not g[0].isdigit() else "PIN_MAP_" + g


def _block(prefix: str, row: dict, family: str, used: set) -> tuple[list[str], dict]:
    name = f"{prefix}_{c_ident(row['leaf'])}"
    if name in used:                         # two pins on one net
        name = f"{name}_{c_ident(row['name'])}"
    used.add(name)
    g = row["gpio"]
    defines: list[tuple[str, str]] = []
    if g is not None:
        if g["port"] is not None:
            port = f"'{g['port']}'" if g["port"].isalpha() else g["port"]
            defines += [(f"{name}_PORT", port), (f"{name}_PORT_INDEX", str(g["port_index"]))]
        defines.append((f"{name}_PIN", str(g["pin"])))
        if g["number"] is not None and family == "nrf":
            defines.append((f"{name}_GPIO_NUM", str(g["number"])))
    pkg = row["pin"]
    defines.append((f"{name}_PKG_PIN", str(int(pkg)) if pkg.isdigit() else f'"{pkg}"'))
    sig = f" {row['signal'].upper()}" if row.get("signal") else ""
    todo = row.get("todo") if row["how"] == "named" else None
    pad_todo = row.get("pad_todo")
    if pad_todo and pad_todo in (todo or ""):
        pad_todo = None              # the TODO above already says it
    lines = [f"/* {_com(row['leaf'])}: package pin {_com(pkg)} ({_com(row['name'])}){sig}"
             + ("" if row["net"] == row["leaf"] else f"; net {_com(row['net'])}"),
             f" * {_com(row['basis'])}"
             + (f"\n * not derived: {_com(todo)}" if todo else "")
             + ("" if g is not None or row.get("pad_todo") else
                "\n * the pin name carries no port/pin this tool reads")
             + (f"\n * {_com(pad_todo)}" if pad_todo else "") + " */"]
    width = max(len(n) for n, _ in defines)
    lines += [f"#define {n.ljust(width)} {v}" for n, v in defines]
    return lines, {"net": row["net"], "pin": pkg, "name": row["name"],
                   "macro": name, "how": row["how"],
                   "defines": [n for n, _ in defines],
                   **({"todo": row["pad_todo"]} if row.get("pad_todo") else {})}


def c_header(stem: str, groups: list[dict]) -> tuple[str, list[dict]]:
    """The header text and, per MCU, ``{ref, value, family, groups,
    defines: [{net, pin, name, macro, how, defines}], unnamed, unconnected}``."""
    guard = _guard(stem)
    out = [f"/* {stem}.pin_map.h — MCU pin assignment read from KiCad's netlist",
           f" * of {stem}.kicad_sch by kicad_mcp export_pin_map (format=c_header).",
           " * One block per MCU pin on a named net. Generated: edit the schematic,",
           " * not this file. */",
           f"#ifndef {guard}", f"#define {guard}", ""]
    report = []
    used: set = set()
    for g in groups:
        prefix = c_ident(g["ref"])
        title = f"{g['ref']} — {g['value']} ({g['lib_id']}), family {g['family']}"
        out.append(f"/* ===== {_com(title)} ===== */")
        if "table_missing" in g:
            out.append(f"/* no pin-function table: {_com(g['table_missing'])} */")
        entries = []
        for key, rows in g["groups"].items():
            hows = sorted({r["how"] for r in rows})
            out.append(f"\n/* ---- {key} — " + "; ".join(_GROUP_TITLES[h] for h in hows)
                       + " ---- */")
            for row in rows:
                lines, entry = _block(prefix, row, g["family"], used)
                out += lines
                entries.append(entry)
        if g["unnamed"]:
            out.append("\n/* On auto-named nets (label the net to get a define): "
                       + ", ".join(f"{_com(u['name'])} ({_com(leaf(u['net']))})"
                                   for u in g["unnamed"]) + " */")
        if g["unconnected"]:
            out.append("/* Unconnected / no-connect: " + ", ".join(
                _com(n) for n in g["unconnected"]) + " */")
        out.append("")
        report.append({"ref": g["ref"], "value": g["value"], "family": g["family"],
                       "groups": {k: len(v) for k, v in g["groups"].items()},
                       "defines": entries, "unnamed": g["unnamed"],
                       "unconnected": g["unconnected"],
                       **({"table_missing": g["table_missing"]} if "table_missing" in g
                          else {"table_source": g.get("table_source")})})
    out += [f"#endif /* {guard} */", ""]
    return "\n".join(out), report


def _compiler() -> str | None:
    for cc in ("cc", "gcc", "clang"):
        path = shutil.which(cc)
        if path:
            return path
    return None


def compile_check(header: str, name: str = "pin_map.h") -> dict:
    """Compile ``header`` (``-std=c99 -Wall -Wextra -Werror -fsyntax-only``)
    from a translation unit that includes it twice (the guard) and uses every
    macro. ``{ran, ok, compiler, stderr}``, or ``{ran: False, reason}``."""
    cc = _compiler()
    if cc is None:
        return {"ran": False, "reason": "no C compiler (cc, gcc, clang) on PATH"}
    pairs = re.findall(r"^#define (\w+) +(.+)$", header, flags=re.MULTILINE)
    macros = [m for m, v in pairs if not m.endswith("_PIN_MAP_H")]
    body = "\n".join(
        (f"const char *use_{i} = {m};" if v.startswith('"') else f"long use_{i} = {m};")
        for i, (m, v) in enumerate(pairs) if m in macros)
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_pinmap_c_") as td:
        h = Path(td) / name
        h.write_text(header, encoding="utf-8")
        tu = Path(td) / "check.c"
        tu.write_text(f'#include "{name}"\n#include "{name}"\n{body}\n'
                      "int main(void) { return 0; }\n", encoding="utf-8")
        res = subprocess.run(
            [cc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-fsyntax-only",
             "-Wno-unused-variable", str(tu)],
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=60, check=False)
    return {"ran": True, "ok": res.returncode == 0, "proves": SYNTAX_ONLY,
            "compiler": Path(cc).name,
            "macros": len(macros), "stderr": res.stderr.strip()[-2000:]}
