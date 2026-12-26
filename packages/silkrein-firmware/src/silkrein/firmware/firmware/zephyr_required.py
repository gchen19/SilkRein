"""SR-2675 — the properties Zephyr's bindings REQUIRE on every node the board
enables, and what the skeleton does about each one.

A skeleton that names a property as a ``TODO`` comment does not build:
edtlib stops at the first enabled node that lacks a ``required: true``
property (``current-speed`` on a UART, ``clock-frequency`` on ``&rcc``,
``zephyr,gain`` on an ADC channel), one error per run. So, with a Zephyr
workspace, the board as written is read back (:mod:`zephyr_dts_read`, the
SoC ``.dtsi`` chain plus the skeleton's own files), and every node that ends
up ``okay`` is held against its binding (:mod:`zephyr_bindings`). Each
required property is then one of:

``soc``          set by the SoC ``.dtsi`` (``reg``, ``interrupts``, ``clocks``)
``board``        written by the skeleton from the schematic (``pinctrl-0``,
                 an ADC channel's ``reg``, an nRF ``zephyr,input-positive``)
``placeholder``  NOT in the schematic; written with a value that compiles and
                 a ``TODO`` comment on the same line — only with
                 ``placeholders=True``
``todo``         not in the schematic, and left out (the default): the node
                 carries a ``REQUIRED … not set`` comment and ``west build``
                 stops on it until firmware fills it in

A placeholder is a stand-in to get a first build, never a reading: the value
is the binding's own ``default``, its first ``enum`` entry, or a fixed
choice named here (115200 baud; the SoC's HSI as system clock at /1). A
required property with none of those stays a ``todo`` even with
placeholders — and the result says so.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkrein.firmware.firmware import zephyr as Z
from silkrein.firmware.firmware.zephyr_bindings import requirement
from silkrein.firmware.firmware.zephyr_dts_read import DtNode, read_tree

__all__ = ["apply"]

#: #465 — a property the binding calls optional and the driver's C code does
#: not: with the driver enabled the build stops on it.
_DRIVER_NEEDS = {"raspberrypi,pico-uart": ("current-speed",),
                 "espressif,esp32-uart": ("current-speed",),
                 "raspberrypi,pico-i2c": ("clock-frequency",),
                 "espressif,esp32-i2c": ("clock-frequency",)}
_OPENER = "^(\t*)(?:&{0}|{0}:\\s*[^\\s{{]+) \\{{$"
_ADC_MACROS = re.compile(r"\bADC_ACQ_TIME_DEFAULT\b")


def _include_dirs(tree) -> list[Path]:
    b = tree.base
    dirs = [*(b / "dts" / d for d in ("arm", "xtensa", "riscv", "common", "vendor")),
            b / "dts", b / "include"]
    if tree.hal_stm32 is not None:
        dirs.append(tree.hal_stm32 / "dts")
    return dirs


def _ours(texts: list[str]) -> dict[str, list[str]]:
    """Labels the skeleton's files enable, with the child nodes it writes
    under each (``{'adc1': ['channel@5'], 'pwm1': []}``)."""
    out: dict[str, list[str]] = {}
    for text in texts:
        current = None
        for ln in text.splitlines():
            m = re.match(r"^&(\w+) \{$", ln) or re.match(r"^\t(\w+): \w+ \{$", ln)
            if m:
                current = m.group(1)
                out.setdefault(current, [])
                continue
            c = re.match(r"^\t(\w+@\w+) \{$", ln)
            if c and current is not None and c.group(1) not in out[current]:
                out[current].append(c.group(1))
            if ln == "};":
                current = None
    return out


def _fmt(spec: dict, value) -> str:
    kind = (spec or {}).get("type")
    if kind == "string":
        return f'"{value}"'
    if kind == "boolean":
        return ""
    return f"<{value}>"


def _hsi(labels: dict[str, DtNode]) -> str | None:
    hsi = labels.get("clk_hsi")
    return hsi.props.get("clock-frequency") if hsi is not None else None


def _placeholder(prop: str, spec: dict, compat: str, family: str,
                 labels: dict[str, DtNode]) -> tuple[str, str] | None:
    """``(value text, why this stand-in)`` or ``None``."""
    fixed = {
        "current-speed": ("<115200>", "a common baud rate; the schematic has none"),
        "zephyr,gain": ('"ADC_GAIN_1_6"' if family == "nrf" else '"ADC_GAIN_1"',
                        ("front-end gain is firmware's; with the reference it sets "
                         "the input range")),
        "zephyr,reference": ('"ADC_REF_INTERNAL"', "the reference is firmware's"),
        **({"clock-frequency": ("<I2C_BITRATE_STANDARD>",
                                "100 kHz, which every I2C device takes")}
           if "clock-frequency" in _DRIVER_NEEDS.get(compat, ()) else {}),
        "zephyr,acquisition-time": ("<ADC_ACQ_TIME_DEFAULT>",
                                    "sample time depends on the source impedance"),
    }
    if prop in fixed:
        return fixed[prop]
    if compat.endswith("-rcc"):
        if prop.endswith("-prescaler"):
            return "<1>", "bus clock = system clock; firmware picks the prescalers"
        if prop == "clock-frequency" and _hsi(labels):
            return _hsi(labels), ("the SoC's HSI frequency, with clocks = <&clk_hsi> "
                                  "— firmware picks the clock tree")
    if (spec or {}).get("default") is not None:
        return _fmt(spec, spec["default"]), "the binding's default"
    if (spec or {}).get("enum"):
        return _fmt(spec, spec["enum"][0]), "the binding's first allowed value"
    return None


def _rel(tree, path: str) -> str:
    try:
        return str(Path(path).relative_to(tree.base))
    except ValueError:
        return path


def _check(label: str, node: DtNode, child: str | None, req, tree) -> dict:
    target = node.children.get(child) if child else node
    names = req["child_required"] if child else req["required"]
    specs = req["child_properties"] if child else req["properties"]
    row = {"node": f"&{label}" + (f"/{child}" if child else ""),
           "compatible": req["compatible"], "binding": _rel(tree, req["binding"]),
           "required": list(names), "set": {}, "missing": []}
    for p in names:
        if target is not None and p in target.props:
            row["set"][p] = "board" if child else "soc"     # the caller re-reads ours
        else:
            row["missing"].append({"property": p, "spec": specs.get(p) or {}})
    wants = [] if child else [p for p in _DRIVER_NEEDS.get(req["compatible"], ())
                              if p not in names]
    if wants:
        row["driver_needs"] = wants
        row["missing"] += [{"property": p, "spec": specs.get(p) or {}} for p in wants
                           if p not in node.props]
    return row


def _board_set(label: str, node: DtNode, texts: list[str]) -> set[str]:
    """Properties the skeleton's own text sets on ``label``."""
    out: set[str] = set()
    rx = re.compile(_OPENER.format(re.escape(label)))
    for text in texts:
        lines = text.splitlines()
        for i, ln in enumerate(lines):
            m = rx.match(ln)
            if not m:
                continue
            depth = len(m.group(1)) + 1
            for nxt in lines[i + 1:]:
                if nxt.startswith("\t" * (depth - 1) + "};"):
                    break
                pm = re.match("^" + "\t" * depth + r"([#\w,.-]+)( =|;)", nxt)
                if pm:
                    out.add(pm.group(1))
    return out


def _insert(text: str, label: str, child: str | None, lines: list[str]) -> tuple[str, bool]:
    """Insert ``lines`` (unindented) at the top of ``label``'s block (or of
    its ``child``); ``(text, False)`` when the block is not in ``text``."""
    rows = text.split("\n")
    rx = re.compile(_OPENER.format(re.escape(label)))
    for i, ln in enumerate(rows):
        m = rx.match(ln)
        if not m:
            continue
        indent = m.group(1) + "\t"
        at = i
        if child is not None:
            want = f"{indent}{child} {{"
            at = next((j for j in range(i + 1, len(rows)) if rows[j] == want), None)
            if at is None:
                return text, False
            indent += "\t"
        rows[at + 1:at + 1] = [indent + x for x in lines]
        return "\n".join(rows), True
    return text, False


def _line(prop: str, value: str, why: str) -> str:
    head = prop if value == "" else f"{prop} = {value}"
    return f"{head}; /* TODO placeholder: {Z._c(why)} */"


def _plan(rows: list[dict], family: str, labels: dict, placeholders: bool) -> None:
    for row in rows:
        row["placeholder"], row["todo"] = {}, []
        for miss in row["missing"]:
            hit = (_placeholder(miss["property"], miss["spec"], row["compatible"], family,
                                labels) if placeholders else None)
            if hit is None:
                row["todo"].append(miss["property"])
            else:
                row["placeholder"][miss["property"]] = {"value": hit[0], "why": hit[1]}


def _write(dts: str, rows: list[dict], labels: dict) -> str:
    """Put each row's placeholders / REQUIRED comment into the DTS."""
    extra: list[str] = []
    needs_hsi = False
    for row in rows:
        label, _, child = row["node"][1:].partition("/")
        child = child or None
        lines = [_line(p, v["value"], v["why"]) for p, v in row["placeholder"].items()]
        if row["compatible"].endswith("-rcc") and "clock-frequency" in row["placeholder"] \
                and "clocks" not in labels[label].props:
            lines.append(_line("clocks", "<&clk_hsi>", "system clock from the HSI"))
            needs_hsi = True
        if row["todo"]:
            lines += _comment(
                f"REQUIRED by {Path(row['binding']).name}"
                f"{' or its driver' if 'driver_needs' in row else ''}, not set: "
                f"{', '.join(row['todo'])} — not in the schematic; west build stops "
                f"here until firmware sets "
                f"{'it' if len(row['todo']) == 1 else 'them'} (export_pin_map "
                f"placeholders=True writes compiling stand-ins)")
        if not lines:
            continue
        dts, done = _insert(dts, label, child, lines)
        if not done:
            extra += [f"&{label} {{", *["\t" + x for x in lines], "};", ""]
    if needs_hsi and "clk_hsi" in labels and labels["clk_hsi"].status != "okay":
        extra += ["&clk_hsi {", "\t" + _line("status", '"okay"', "the HSI runs the "
                                               "system clock placeholder above"), "};", ""]
    if any(_ADC_MACROS.search(v["value"]) for r in rows for v in r["placeholder"].values()):
        dts = re.sub(r"(\n#include [^\n]+)(?![\s\S]*\n#include )",
                     r"\1\n#include <zephyr/dt-bindings/adc/adc.h>", dts, count=1)
    if extra:
        mark = "\n/*\n * TODO — "
        at = dts.find(mark)
        at = len(dts) if at < 0 else at + 1
        dts = dts[:at] + "\n".join(extra) + "\n" + dts[at:]
    return dts


def _comment(text: str) -> list[str]:
    from silkrein.firmware.firmware.zephyr_board import _block
    return _block(text)


def apply(files: dict[str, str], board: str, family: str, tree,
          placeholders: bool = False) -> tuple[dict[str, str], dict]:
    """Read the board back through the SoC devicetree, check every enabled
    node against its binding, and write placeholders or ``REQUIRED``
    comments. ``(files, report)``; without a workspace the files are
    unchanged and the report says the bindings were not read."""
    if tree is None:
        return files, {"checked": False, "placeholders": False, "nodes": [], "reason": (
            "no Zephyr workspace was given: the bindings that say which "
            "properties are required were not read"
            + ("; placeholders=True needs zephyr_base for the same reason"
               if placeholders else ""))}
    root = f"boards/{board}"
    # an ESP32's is <board>_procpu.dts: one per core
    dts_key = next(k for k in files if k.endswith(".dts"))
    pin_key = f"{root}/{board}-pinctrl.dtsi"
    overlay = {"<board>.dts": files[dts_key]}
    texts = [files[dts_key]]
    if pin_key in files:
        overlay[f"{board}-pinctrl.dtsi"] = files[pin_key]
        texts.append(files[pin_key])
    dt = read_tree("<board>.dts", _include_dirs(tree), overlay)
    labels: dict[str, DtNode] = dt["labels"]
    ours = _ours(texts)
    bindings = tree.base / "dts" / "bindings"
    rows: list[dict] = []
    seen: set[int] = set()
    for label, node in labels.items():
        if id(node) in seen or node.status != "okay" or not node.compatible:
            continue
        seen.add(id(node))
        req = requirement(bindings, node.compatible)
        if req is None:
            continue
        mine = next((x for x in node.labels if x in ours), None)
        row = _check(mine or label, node, None, req, tree)
        board_props = _board_set(mine, node, texts) if mine else set()
        for p in row["set"]:
            row["set"][p] = "board" if p in board_props else "soc"
        if mine is not None or row["missing"]:
            rows.append(row)
        for child in (ours.get(mine) or []) if mine else []:
            crow = _check(mine, node, child, req, tree)
            if crow["required"]:
                rows.append(crow)
    _plan(rows, family, labels, placeholders)
    out = dict(files)
    out[dts_key] = _write(files[dts_key], rows, labels)
    for row in rows:
        for miss in row["missing"]:
            miss.pop("spec", None)
        row["missing"] = [m["property"] for m in row["missing"]]
    return out, {"checked": True, "placeholders": placeholders,
                 "dts_files_read": len(dt["read"]), "includes_not_found": dt["missing"],
                 "nodes": rows,
                 "todo": sum(len(r["todo"]) for r in rows),
                 "placeholder": sum(len(r["placeholder"]) for r in rows)}
