"""KiCad 5 legacy schematics (``EESchema Schematic File Version 4``) under kicad-cli 10 (SR-2296).

kicad-cli 10 still OPENS a legacy ``.sch`` — ERC runs, the sheet plots — but it never
links the symbols to a library. Measured on the OCP Discovery power board
(``08f154a``, 46 ``$Comp`` blocks, a complete ``discovery-cache.lib``):

* the exported netlist has **zero** components (the shipped 2019 netlist has 52 nodes);
* the SVG plot draws every reference/value field and every wire, and **no** symbol body
  or pin;
* ERC therefore reports every wire as touching nothing — 26 ``wire_dangling`` errors and
  78 ``unconnected_wire_endpoint`` warnings — and not a single pin-level violation,
  which no real schematic with 46 symbols produces;
* the cache library itself is fine: ``kicad-cli sym upgrade`` turns it into 6 symbols
  with all 18 pins. Neither a project ``sym-lib-table`` (legacy or converted) nor a
  ``.kicad_pro`` beside the sheet changes any of the above;
* ``pcb drc --schematic-parity`` SEGFAULTS (rc 139) when that ``.sch`` sits beside the
  board — the same board with no ``.sch``, or with only the ``.pro``, runs clean.

So an ERC report on a legacy sheet whose symbols did not link says nothing about the
design. This module recognises the case so ``verify`` can say so instead of reporting
the dangling wires as design errors, or skipping the sheet as "no schematic found".
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

#: First line of every KiCad 4/5 schematic (KiCad 6+ files start with ``(kicad_sch``).
LEGACY_SCH_MAGIC = "EESchema Schematic File Version"

#: ERC types that an unlinked sheet produces from its wires alone. With no pins on the
#: sheet nothing but another wire can touch a wire, so every one of these is the import,
#: not the design.
UNLINKED_ARTIFACT_TYPES: frozenset[str] = frozenset({
    "wire_dangling",
    "unconnected_wire_endpoint",
})

_COMP_RE = re.compile(r"^\$Comp\s*$(.*?)^\$EndComp\s*$", re.MULTILINE | re.DOTALL)
_L_RE = re.compile(r"^L (\S+) (\S+)", re.MULTILINE)
_NETLIST_COMP_RE = re.compile(r"\(comp\s+\(ref\b|<comp\s+ref=")


def is_legacy_schematic(path: Path | str) -> bool:
    """True when ``path`` is a readable KiCad 4/5 legacy schematic."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.readline().startswith(LEGACY_SCH_MAGIC)
    except OSError:
        return False


def legacy_sibling(path: Path | str) -> Path | None:
    """The same-stem legacy ``.sch`` beside a project/board/schematic path, if any.

    Returns ``None`` when there is a KiCad 6+ ``.kicad_sch`` with that stem (that one is
    the schematic) or when the ``.sch`` is missing or not a legacy file.
    """
    p = Path(path)
    if p.suffix == ".sch":
        return p if is_legacy_schematic(p) else None
    if p.with_suffix(".kicad_sch").exists():
        return None
    sch = p.with_suffix(".sch")
    return sch if is_legacy_schematic(sch) else None


def legacy_symbols(path: Path | str) -> dict:
    """Count the ``$Comp`` blocks of a legacy sheet.

    ``power`` counts virtual references (``#PWR``, ``#FLG``) — they never reach a
    netlist as components; ``placed`` is everything else, i.e. what a correctly
    linked sheet would put in the netlist.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    total = power = 0
    lib_ids: set[str] = set()
    for block in _COMP_RE.findall(text):
        m = _L_RE.search(block)
        if not m:
            continue
        total += 1
        lib_ids.add(m.group(1))
        if m.group(2).startswith("#"):
            power += 1
    return {"total": total, "power": power, "placed": total - power,
            "lib_ids": sorted(lib_ids)}


def netlist_component_count(netlist_text: str) -> int:
    """Components in a kicad-cli netlist (``kicadsexpr`` or ``kicadxml``)."""
    return len(_NETLIST_COMP_RE.findall(netlist_text or ""))


def diagnose_legacy_erc(
    sch: Path | str,
    erc_report: Any,
    netlist_components: int | None,
) -> dict:
    """Say whether an ERC report on a legacy sheet describes the design.

    ``netlist_components`` is the component count of kicad-cli's netlist export of the
    same sheet (``None`` when the export failed). The sheet's symbols are judged
    LINKED only when that count reaches the number of placed (non-power) ``$Comp``
    blocks; otherwise ``erc_trustworthy`` is false — the report can neither clear nor
    condemn the design. Only when NO symbol linked (the measured kicad-cli 10 case) are
    the ``UNLINKED_ARTIFACT_TYPES`` violations attributed to the import: on a partly
    linked sheet a dangling wire may be a real one, so nothing is attributed.

    The KiCad-reported violations are left alone; this only annotates them.
    """
    symbols = legacy_symbols(sch)
    linked = (netlist_components is not None
              and netlist_components >= symbols["placed"] > 0)
    by_type: dict[str, int] = {}
    if isinstance(erc_report, dict):
        for sheet in erc_report.get("sheets") or ():
            for v in (sheet or {}).get("violations") or ():
                if isinstance(v, dict):
                    t = str(v.get("type"))
                    by_type[t] = by_type.get(t, 0) + 1
    none_linked = netlist_components == 0 and symbols["placed"] > 0
    artifacts = {t: n for t, n in by_type.items()
                 if none_linked and t in UNLINKED_ARTIFACT_TYPES}
    out = {
        "legacy_format": True,
        "sch": str(sch),
        "symbols_in_file": symbols["total"],
        "placed_symbols": symbols["placed"],
        "netlist_components": netlist_components,
        "symbols_linked": linked,
        "erc_trustworthy": linked,
        "violations_by_type": dict(sorted(by_type.items())),
        "import_artifacts": dict(sorted(artifacts.items())),
        "import_artifact_count": sum(artifacts.values()),
    }
    if not linked:
        if netlist_components is None:
            what = "exported no netlist for"
        else:
            what = f"linked {netlist_components} of {symbols['placed']} placed symbols in"
        out["reason"] = (
            f"kicad-cli {what} this KiCad 5 legacy schematic, so its ERC does not "
            "grade the design"
            + (": with no pins on the sheet every wire touches only wires, and the "
               "wire_dangling / unconnected_wire_endpoint findings are import "
               "artifacts, not design errors" if none_linked else "")
            + ". Convert the sheet in the KiCad 10 GUI (open it, save as .kicad_sch) "
            "to get an ERC that does."
        )
    return out


def legacy_erc(cli, sch: Path | str, report_path: Path | None = None) -> tuple[Any, dict]:
    """Run ERC on a legacy sheet and diagnose it: ``(CliResult, diagnosis)``.

    The netlist export that decides whether the symbols linked goes to a temporary
    directory; the ERC report goes to ``report_path``, as :meth:`KiCadCli.erc` has it.
    """
    import tempfile

    erc = cli.erc(sch, report_path=report_path)
    count: int | None = None
    with tempfile.TemporaryDirectory(prefix="legacy_sch_") as tmp:
        net = Path(tmp) / "netlist.net"
        res = cli.export_netlist(sch, net, fmt="kicadsexpr")
        if res.ok and net.exists():
            count = netlist_component_count(net.read_text(errors="replace"))
    return erc, diagnose_legacy_erc(sch, erc.report, count)
