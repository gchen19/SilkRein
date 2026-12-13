"""SR-2597 — the vendor's own spellings, read from a Zephyr workspace on disk.

Nothing goes from a KiCad netlist to devicetree upstream (the research is on
SR-2597), so the generator is ours. The NAMES it has to write are not ours:

* an STM32 pinctrl node label (``i2c1_scl_pa9``) is whatever ``hal_stm32``'s
  ``genpinctrl`` wrote into the SoC's ``-pinctrl.dtsi``. On every series but
  F1 that is ``<signal>_p<port><pin>``; on F1 it also carries the remap
  (``i2c1_scl_remap1_pb8``) and, for SPI, the role
  (``spi1_sck_master_pa5``);
* that file's name groups memory variants (``stm32f103c(8-b)tx-pinctrl.dtsi``);
* the SoC Kconfig symbol is ``SOC_STM32L451XX`` on L4 and ``SOC_STM32F103X8``
  on F1.

So each of them is a :func:`fact`: a value, whether it was CHECKED against
the tree, the basis, and — when it could not be established — a ``todo`` that
names the candidates. With a workspace (``zephyr_base=`` or ``$ZEPHYR_BASE``)
they are read; without one, only what the vendor's naming rule fixes is
written, and it is marked unchecked. Nothing is vendored into this repo: the
generated pinctrl set alone is 2,144 files.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from silkroute.firmware.firmware.zephyr_west import find_hal_stm32

__all__ = ["ZephyrTree", "find_tree", "is_stm32f1", "nrf_facts", "stm32_facts",
           "stm32_part"]

_NODE = re.compile(r"^\s*(?:/omit-if-no-ref/\s*)?([a-z0-9_]+)\s*:\s*\1\s*\{", re.MULTILINE)
_NODE_NAME = re.compile(r"(.+)_p([a-z])(\d{1,2})")
_F1_EXTRA = re.compile(r"_REMAP\d+|_(?:MASTER|SLAVE)$")
# STM32 <family><line><pin count><flash size><package>: one family letter and
# a three-character line (L451, G0B1, L4R5), or WB / WL / WBA and two digits.
_STM_PART = re.compile(r"STM32(?:(WBA|WB|WL)(\d{2})|([A-Z])(\d[0-9A-Z]{2}))"
                       r"([A-Z])([0-9A-Z])([A-Z])")
# no real build variant has an X in it; ``nRF52832-QFxx`` leaves it open
_NRF_PART = re.compile(r"(NRF\d{2}[0-9A-Z]*?\d[A-Z]?)[-_ ]([A-WYZ]{2}[A-WYZ0-9]{2})(?![A-Z0-9])")


@dataclass
class ZephyrTree:
    """A Zephyr checkout (``<workspace>/zephyr``) and ``hal_stm32`` wherever
    the workspace keeps it (:mod:`zephyr_west`, SR-2639): ``hal_basis`` says
    which source answered, ``hal_tried`` what was looked at before it."""
    base: Path
    hal_stm32: Path | None
    origin: str
    hal_basis: str = ""
    hal_tried: list[str] = field(default_factory=list)

    def describe(self) -> dict:
        version = None
        vfile = self.base / "VERSION"
        if vfile.is_file():
            kv = dict(re.findall(r"^(\w+)[ \t]*=[ \t]*(\S*)", vfile.read_text(), re.MULTILINE))
            version = ".".join(kv.get(k, "?") for k in
                               ("VERSION_MAJOR", "VERSION_MINOR", "PATCHLEVEL"))
            if kv.get("EXTRAVERSION"):
                version += f"-{kv['EXTRAVERSION']}"
        return {"zephyr_base": str(self.base), "origin": self.origin,
                "version": version,
                "hal_stm32": str(self.hal_stm32) if self.hal_stm32 else None,
                "hal_stm32_basis": self.hal_basis, "hal_stm32_tried": list(self.hal_tried)}


def find_tree(zephyr_base: Path | str | None = None) -> ZephyrTree | None:
    """The tree at ``zephyr_base``, else at ``$ZEPHYR_BASE``, else ``None``.
    A path the caller names that is not a Zephyr checkout is an error; an
    unset or stale environment variable is not."""
    explicit = zephyr_base is not None
    raw = zephyr_base if explicit else os.environ.get("ZEPHYR_BASE")
    if not raw:
        return None
    base = Path(raw).expanduser()
    if not (base / "dts").is_dir() or not (base / "soc").is_dir():
        if explicit:
            msg = (f"zephyr_base {base} is not a Zephyr checkout (no dts/ and "
                   f"soc/ under it); pass the workspace's zephyr directory")
            raise ValueError(msg)
        return None
    hal, basis, tried = find_hal_stm32(base)
    return ZephyrTree(base=base, hal_stm32=hal,
                      origin="zephyr_base argument" if explicit else "$ZEPHYR_BASE",
                      hal_basis=basis, hal_tried=tried)


def fact(value: str | None, checked: bool, basis: str, todo: str | None = None) -> dict:
    return {"value": value, "checked": checked, "basis": basis, "todo": todo}


def _names(mcu: dict) -> list[str]:
    """Part-number texts to read, most specific first: the VALUE the designer
    typed (``STM32L451CET6TR``), then the symbol name (``STM32L451CETx``)."""
    out = []
    for text in (mcu.get("value") or "", (mcu.get("lib_id") or "").rsplit(":", 1)[-1]):
        if text and text.upper() not in out:
            out.append(text.upper())
    return out


# --------------------------------------------------------------------------
# STM32
# --------------------------------------------------------------------------

def stm32_part(mcu: dict) -> dict | None:
    """``STM32L451CET6TR`` → ``{line: 'STM32L451', series: 'l4', pins: 'C',
    flash: 'E', package: 'T', text: 'stm32l451cet6tr'}``."""
    for text in _names(mcu):
        m = _STM_PART.search(text)
        if m:
            wfam, wline, fam, line, pins, flash, package = m.groups()
            return {"line": f"STM32{wfam or fam}{wline or line}",
                    "series": (wfam or fam + line[0]).lower(),
                    "pins": pins, "flash": flash, "package": package,
                    "text": text[m.start():].lower()}
    return None


def is_stm32f1(mcu: dict) -> bool:
    part = stm32_part(mcu)
    return bool(part and part["series"] == "f1")


def _stem_regex(stem: str) -> re.Pattern:
    """``stm32f103c(8-b)tx`` → a pattern for the part numbers the file covers:
    ``(8-b)`` is ST's list of alternatives, a bare ``x`` any one character."""
    out = []
    for tok in re.split(r"(\([^)]*\))", stem):
        if tok.startswith("("):
            out.append("(?:" + "|".join(re.escape(a) for a in tok[1:-1].split("-")) + ")")
        else:
            out.append("".join("." if ch == "x" else re.escape(ch) for ch in tok))
    return re.compile("".join(out))


def _pinctrl_file(mcu: dict, part: dict, tree: ZephyrTree | None) -> tuple[dict, Path | None]:
    rel = f"st/{part['series']}"
    shape = (f"{part['line'].lower()}{part['pins'].lower()}?{part['package'].lower()}?"
             f"-pinctrl.dtsi")
    if tree is None or tree.hal_stm32 is None:
        why = ("no Zephyr workspace was given" if tree is None else
               f"no hal_stm32 beside {tree.base}; tried: {'; '.join(tree.hal_tried)}")
        return fact(None, False, why, (
            f"#include <{rel}/…-pinctrl.dtsi> — hal_stm32 names the file per "
            f"package and groups memory variants (stm32f103c(8-b)tx-pinctrl.dtsi), "
            f"so it is looked up, not spelled: {shape} under "
            f"modules/hal/stm32/dts/{rel}/, or pass zephyr_base")), None
    folder = tree.hal_stm32 / "dts" / "st" / part["series"]
    files = sorted(folder.glob(f"{part['line'].lower()}*-pinctrl.dtsi"))
    hits: list[tuple[int, Path]] = []
    for text in [n.lower() for n in _names(mcu)]:
        for f in files:
            stem = f.name.removesuffix("-pinctrl.dtsi")
            # a symbol name (``stm32l451cetx``) ends in the same ``x`` the
            # file name does, and ``.`` takes it
            if _stem_regex(stem).match(text):
                hits.append((len(stem), f))
        if hits:
            break
    if not hits:
        return fact(None, True, f"searched {folder}", (
            f"no {part['line'].lower()}*-pinctrl.dtsi under {folder} matches "
            f"{' / '.join(_names(mcu))}"
            + (f"; that directory has {', '.join(f.name for f in files)}" if files
               else ""))), None
    longest = max(n for n, _ in hits)
    best = sorted({f for n, f in hits if n == longest})
    if len(best) > 1:
        return fact(None, True, f"searched {folder}", (
            f"{len(best)} pinctrl files match {mcu.get('value')}: "
            f"{', '.join(f.name for f in best)}")), None
    return fact(f"{rel}/{best[0].name}", True,
                f"hal_stm32 file matching {mcu.get('value')}: {best[0]}"), best[0]


def _pinctrl_nodes(path: Path) -> dict[tuple[str, str], list[str]]:
    """``{(pad, FUNCTION): [node labels]}`` — ``('PA5', 'SPI1_SCK')`` maps to
    both ``spi1_sck_master_pa5`` and ``spi1_sck_slave_pa5`` on an F1."""
    nodes: dict[tuple[str, str], list[str]] = {}
    for m in _NODE.finditer(path.read_text(encoding="utf-8", errors="replace")):
        n = _NODE_NAME.fullmatch(m.group(1))
        if n is None or n.group(1) == "analog":
            continue
        fn = _F1_EXTRA.sub("", n.group(1).upper())
        nodes.setdefault((f"P{n.group(2).upper()}{int(n.group(3))}", fn), []).append(m.group(1))
    return nodes


def _grep_one(files: list[Path], pattern: str, candidates: list[str]) -> list[str]:
    found = []
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        for c in candidates:
            if c not in found and re.search(pattern.format(re.escape(c)), text, re.MULTILINE):
                found.append(c)
    return [c for c in candidates if c in found]


def _kconfig_soc_name(kfiles: list[Path], sym: str | None, yml: Path) -> dict | None:
    """SR-2702 — the SoC name Zephyr itself maps the symbol to: ``config SOC``'s
    ``default "stm32f103xb" if SOC_STM32F103XB || SOC_STM32F103X8`` in the
    series' ``Kconfig.soc``. An F103C8 has no ``stm32f103x8`` in soc.yml; this
    line is how Zephyr builds it as ``stm32f103xb``. ``None`` when no single
    default names the symbol, or soc.yml does not list the name it gives."""
    if not sym:
        return None
    rx = re.compile(rf'^\s*default\s+"([a-z0-9_]+)"\s+if\b[^\n]*\b{re.escape(sym)}\b',
                    re.MULTILINE)
    hits = {(m.group(1), f) for f in kfiles
            for m in rx.finditer(f.read_text(encoding="utf-8", errors="replace"))}
    if len({n for n, _ in hits}) != 1:
        return None
    name, where = min(hits)
    if not yml.is_file() or not _grep_one([yml], r"^\s*-\s*name:\s*{}\s*$", [name]):
        return None
    return fact(name, True, f'{where}: default "{name}" if … {sym} …, listed in {yml}')


def stm32_facts(mcu: dict, tree: ZephyrTree | None) -> dict:
    """``{part, soc_dtsi, pinctrl_dtsi, kconfig_soc, soc_name, nodes,
    pinctrl_header}`` for an STM32. ``nodes`` is ``None`` without the SoC's
    pinctrl file."""
    part = stm32_part(mcu)
    if part is None:
        todo = (f"{mcu.get('value')} / {mcu.get('lib_id')} is not an ST part number "
                f"this tool can split into line, flash size and package")
        missing = fact(None, False, "part number not understood", todo)
        return {"part": None, "soc_dtsi": missing, "pinctrl_dtsi": missing,
                "kconfig_soc": missing, "soc_name": missing, "nodes": None}
    line, flash = part["line"], part["flash"]
    rel = f"st/{part['series']}/{line.lower()}X{flash.lower()}.dtsi"
    if tree is None:
        soc_dtsi = fact(rel, False, (
            "Zephyr's naming st/<series>/<line>X<flash size>.dtsi; no Zephyr "
            "workspace to check it against"))
    elif (tree.base / "dts" / "arm" / rel).is_file():
        soc_dtsi = fact(rel, True, f"{tree.base / 'dts' / 'arm' / rel} exists")
    else:
        near = sorted(p.name for p in (tree.base / "dts" / "arm" / "st" / part["series"])
                      .glob(f"{line.lower()}*.dtsi"))
        soc_dtsi = fact(None, True, f"{rel} is not in {tree.base}", (
            f"#include the SoC .dtsi: {rel} does not exist in this Zephyr; "
            + (f"candidates {', '.join(near)}" if near else
               f"no {line.lower()}*.dtsi there at all — the SoC may be unsupported")))
    pinctrl, pinctrl_path = _pinctrl_file(mcu, part, tree)
    sym = [f"SOC_{line}X{flash}", f"SOC_{line}XX"]
    if tree is None:
        kconfig = fact(None, False, "no Zephyr workspace was given", (
            f"select {sym[0]} or {sym[1]} — Zephyr spells the SoC symbol per "
            f"series (SOC_STM32F103X8, SOC_STM32L451XX); see "
            f"soc/st/stm32/*/Kconfig.soc"))
        soc_name = fact(None, False, "no Zephyr workspace was given", (
            f"socs: - name: {sym[0][4:].lower()} or {sym[1][4:].lower()} "
            f"(the lower-case SoC symbol; see soc/st/stm32/soc.yml)"))
    else:
        kfiles = sorted((tree.base / "soc" / "st" / "stm32").rglob("Kconfig.soc"))
        got = _grep_one(kfiles, r"^config {}\s*$", sym)
        kconfig = (fact(got[0], True, f"config {got[0]} in {tree.base}/soc/st/stm32")
                   if len(got) == 1 else
                   fact(None, True, "searched soc/st/stm32/*/Kconfig.soc", (
                       f"select the SoC symbol: {' and '.join(got) or 'neither'} of "
                       f"{sym[0]} / {sym[1]} is defined in this Zephyr")))
        yml = tree.base / "soc" / "st" / "stm32" / "soc.yml"
        names = [s[4:].lower() for s in sym]
        got = _grep_one([yml] if yml.is_file() else [], r"^\s*-\s*name:\s*{}\s*$", names)
        listed = re.findall(rf"^\s*-\s*name:\s*({re.escape(line.lower())}\w*)\s*$",
                            yml.read_text(encoding="utf-8", errors="replace"),
                            re.MULTILINE) if yml.is_file() else []
        soc_name = _kconfig_soc_name(kfiles, kconfig["value"], yml) or (
                    fact(got[0], True, f"listed in {yml}") if len(got) == 1 else
                    fact(None, True, f"searched {yml}", (
                        f"socs: - name: {' and '.join(got) or 'neither'} of "
                        f"{names[0]} / {names[1]} is listed in soc.yml; it lists "
                        f"{', '.join(listed) or f'no {line.lower()}* at all'}")))
    return {"part": part, "soc_dtsi": soc_dtsi, "pinctrl_dtsi": pinctrl,
            "kconfig_soc": kconfig, "soc_name": soc_name,
            "nodes": _pinctrl_nodes(pinctrl_path) if pinctrl_path else None}


# --------------------------------------------------------------------------
# Nordic
# --------------------------------------------------------------------------

def nrf_facts(mcu: dict, tree: ZephyrTree | None) -> dict:
    """Nordic spells all three from ``<soc>-<variant>`` (``nRF52832-QFAA`` →
    ``nordic/nrf52832_qfaa.dtsi``, ``SOC_NRF52832_QFAA``, ``nrf52832``) — the
    rule Nordic's own ``west ncs-create-board`` templates use. A symbol that
    leaves the variant open (``nRF52832-QFxx``) or a module gives a TODO."""
    hit = next((m for m in (_NRF_PART.search(t) for t in _names(mcu)) if m), None)
    if hit is None:
        todo = (f"{mcu.get('value')} does not spell <soc>-<variant> (nRF52832-QFAA); "
                f"the build variant picks the SoC .dtsi (nordic/<soc>_<variant>.dtsi) "
                f"and SOC_<SOC>_<VARIANT>")
        missing = fact(None, False, "part number names no build variant", todo)
        return {"part": None, "soc_dtsi": missing, "kconfig_soc": missing,
                "soc_name": missing}
    soc, variant = hit.group(1), hit.group(2)
    rel = f"nordic/{soc.lower()}_{variant.lower()}.dtsi"
    sym, name = f"SOC_{soc}_{variant}", soc.lower()
    rule = "Nordic's <soc>_<variant> naming; no Zephyr workspace to check it against"
    if tree is None:
        return {"part": {"soc": soc, "variant": variant},
                "soc_dtsi": fact(rel, False, rule),
                "kconfig_soc": fact(sym, False, rule), "soc_name": fact(name, False, rule)}
    where = [tree.base / "dts" / root / rel for root in ("arm", "vendor", "common")]
    found = next((p for p in where if p.is_file()), None)
    soc_dtsi = (fact(rel, True, f"{found} exists") if found else
                fact(None, True, f"{rel} is not in {tree.base}",
                     f"#include the SoC .dtsi: {rel} does not exist in this Zephyr"))
    kfiles = sorted((tree.base / "soc" / "nordic").rglob("Kconfig.soc"))
    got = _grep_one(kfiles, r"^config {}\s*$", [sym])
    kconfig = (fact(sym, True, f"config {sym} in {tree.base}/soc/nordic") if got else
               fact(None, True, "searched soc/nordic/*/Kconfig.soc",
                    f"select the SoC symbol: {sym} is not defined in this Zephyr"))
    yml = tree.base / "soc" / "nordic" / "soc.yml"
    got = _grep_one([yml] if yml.is_file() else [], r"^\s*-\s*name:\s*{}\s*$", [name])
    soc_name = (fact(name, True, f"listed in {yml}") if got else
                fact(None, True, f"searched {yml}",
                     f"socs: - name: {name} is not listed in soc.yml"))
    return {"part": {"soc": soc, "variant": variant}, "soc_dtsi": soc_dtsi,
            "kconfig_soc": kconfig, "soc_name": soc_name}
