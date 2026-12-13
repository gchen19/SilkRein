"""SR-2668 — drop extracted functions of peripheral instances the package lacks.

A datasheet's alternate-function table is printed once per DIE, so on a small
package it still lists instances the package does not bond out: STM32L412
WLCSP36 prints ``USART3_TX`` / ``I2C2_SCL`` / ``SPI2_SCK`` on PB10, but ST's
open pin data for that package has no USART3, I2C2 or SPI2 (and its feature
table says 2 USARTs, 2 I2Cs, 1 SPI). Those were every false "can carry" pair
of the SR-2617 bench, and a false "can carry" is the failure that turns a real
``check_pinmux`` violation into a pass.

Two pieces of evidence decide which instances a package has:

``completeness``  the instance's own signals on THIS package's pins. An
                  instance whose core signal set is not bonded out (an I2C
                  with SCL but no SDA, a USART with TX but no RX, an SPI with
                  SCK but neither MOSI nor MISO) is not one the package
                  offers: on the L412 WLCSP36 I2C2 / SPI2 have only PB10's
                  SCL / SCK and USART3 has no RX. Deterministic; needs only
                  the extracted table.
``feature_count`` the "device features and peripheral counts" table (ST's
                  Table 2) for the ordered part's column, which the
                  extraction reads into ``peripheral_counts``. It gives a
                  NUMBER per kind, not names (the L412 T-column says I2C 2 —
                  which are I2C1 and I2C3, not I2C1 and I2C2), so it confirms
                  or vetoes the completeness verdict rather than picking
                  instances on its own. A count of 0 drops every instance of
                  the kind (L431 LQFP48: SDMMC "No").

Per kind: with no count, the incomplete instances are dropped. With a count,
they are dropped when the complete ones already reach it; when the complete
ones fall short of it, nothing is dropped (the table says more exist than
the pins show — an instance may be usable with a partial signal set) and the
disagreement is recorded. A kind with no completeness rule (timers, ADC
channels, …) is only ever dropped by a count of 0.

Dropping is the safe direction for ``check_pinmux``: a wrongly dropped
function becomes a visible ``violation`` a person reads, never a silent pass.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

__all__ = ["KIND_RULES", "drop_absent_instances", "instance_of"]

# kind -> the signal sets of which at least one must be fully bonded out
KIND_RULES: dict[str, tuple[frozenset[str], ...]] = {
    "USART": (frozenset({"TX", "RX"}),),
    "UART": (frozenset({"TX", "RX"}),),
    "LPUART": (frozenset({"TX", "RX"}),),
    "I2C": (frozenset({"SCL", "SDA"}),),
    # RP2040 prints MISO / MOSI as SPIn RX / TX; others SDI / SDO, CIPO / COPI
    "SPI": tuple(frozenset({"SCK", d}) for d in
                 ("MOSI", "MISO", "TX", "RX", "SDO", "SDI", "COPI", "CIPO")),
    "CAN": (frozenset({"TX", "RX"}),),
    "FDCAN": (frozenset({"TX", "RX"}),),
    "SDMMC": (frozenset({"CK", "CMD", "D0"}),),
    "SDIO": (frozenset({"CK", "CMD", "D0"}),),
}
_INST = re.compile(r"^(LPUART|USART|UART|I2C|SPI|FDCAN|CAN|SDMMC|SDIO|I2S|SAI|QUADSPI"
                   r"|OCTOSPI|LPTIM|TIM|ADC|DAC|COMP|OPAMP|SWPMI|DFSDM)(\d*)_([A-Z0-9_]+)$")
# How a feature table spells a kind -> our kind ("I2C" prints as "I 2C").
_KIND_ALIASES = {"USARTS": "USART", "UARTS": "UART", "I2CS": "I2C", "SPIS": "SPI",
                 "LPUARTS": "LPUART", "CANS": "CAN", "SDMMC1": "SDMMC",
                 "SD/MMC": "SDMMC", "SDIO/MMC": "SDIO"}


def _kind_key(raw: str) -> str:
    k = re.sub(r"\s+", "", (raw or "").upper())
    return _KIND_ALIASES.get(k, k)


def instance_of(fn: str) -> tuple[str, str, str] | None:
    """``('USART', 'USART3', 'TX')`` for ``USART3_TX``; ``None`` when the
    function names no peripheral instance this module knows."""
    m = _INST.match(re.sub(r"\s+", "", (fn or "").upper()))
    if not m:
        return None
    kind, num, sig = m.groups()
    sig = re.sub(r"_RTS_DE.*|_DE$", "_RTS", "_" + sig)[1:]
    return kind, f"{kind}{num}", sig


def _complete(kind: str, signals: set[str]) -> bool | None:
    rules = KIND_RULES.get(kind)
    if rules is None:
        return None
    return any(r <= signals for r in rules)


def drop_absent_instances(entries: Iterable[dict],
                          counts: dict[str, int] | None = None
                          ) -> tuple[list[dict], list[dict]]:
    """``(entries, dropped)``: the table without functions of instances the
    package lacks, and one record per dropped instance
    ``{instance, kind, functions: ["PB10:I2C2_SCL", …], reason, evidence}``.

    ``counts`` maps a peripheral kind (``"USART"``, ``"I2C"``) to the number
    the device feature table gives for this part; omitted or ``None`` means
    completeness alone decides. Entries are not mutated."""
    entries = [dict(e, functions=list(e.get("functions") or [])) for e in entries]
    counts = {_kind_key(k): int(v) for k, v in (counts or {}).items() if v is not None}
    signals: dict[str, set[str]] = {}
    kind_of: dict[str, str] = {}
    for e in entries:
        for fn in e["functions"]:
            for part in re.split(r"\s*/\s*", fn):
                hit = instance_of(part)
                if hit:
                    kind, inst, sig = hit
                    signals.setdefault(inst, set()).add(sig)
                    kind_of[inst] = kind
    by_kind: dict[str, list[str]] = {}
    for inst, kind in kind_of.items():
        by_kind.setdefault(kind, []).append(inst)
    absent: dict[str, tuple[str, str]] = {}
    for kind, insts in sorted(by_kind.items()):
        n = counts.get(kind)
        if n == 0:
            for inst in insts:
                absent[inst] = ("feature_count",
                                f"the device feature table gives {kind} 0 for this part")
            continue
        verdict = {i: _complete(kind, signals[i]) for i in insts}
        if None in verdict.values():
            continue
        complete = sorted(i for i, ok in verdict.items() if ok)
        incomplete = sorted(i for i, ok in verdict.items() if not ok)
        if not incomplete:
            continue
        if n is not None and len(complete) < n:
            # the table says more exist than are fully bonded out: keep them
            continue
        for inst in incomplete:
            have = ", ".join(sorted(signals[inst])) or "nothing"
            need = " or ".join("+".join(sorted(r)) for r in KIND_RULES[kind])
            if n is None:
                ev, why = "completeness", (
                    f"only {have} of {inst} is on this package's pins (needs {need}); "
                    f"the AF table is die-level")
            else:
                ev, why = "completeness+feature_count", (
                    f"only {have} of {inst} is on this package's pins (needs {need}), "
                    f"and the device feature table's {kind} {n} is already met by "
                    f"{', '.join(complete)}")
            absent[inst] = (ev, why)
    if not absent:
        return entries, []
    dropped: dict[str, dict] = {}
    for e in entries:
        keep = []
        for fn in e["functions"]:
            parts = re.split(r"\s*/\s*", fn)
            gone = [p for p in parts if (h := instance_of(p)) and h[1] in absent]
            if not gone:
                keep.append(fn)
                continue
            for p in gone:
                inst = instance_of(p)[1]
                ev, why = absent[inst]
                rec = dropped.setdefault(inst, {"instance": inst, "kind": kind_of[inst],
                                                "functions": [], "evidence": ev,
                                                "reason": why})
                rec["functions"].append(f"{e.get('name') or e.get('number')}:{p}")
            rest = [p for p in parts if p not in gone]
            if rest:
                keep.append("/".join(rest))
        e["functions"] = keep
    return entries, [dropped[k] for k in sorted(dropped)]
