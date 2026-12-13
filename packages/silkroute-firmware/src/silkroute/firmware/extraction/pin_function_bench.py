"""SR-2617 — score a datasheet pin-function extraction against ST's own pin data.

:mod:`.pin_function_extractor` is the fallback pin-function source of
``check_pinmux``. For STM32 there is an exact oracle: ST's
``STM32_open_pin_data`` ``mcu/<part>.xml`` (BSD-3-Clause), whose ``<Signal>``
lists KiCad's stock ``MCU_ST_STM32*`` symbols carry verbatim. This module
compares an extracted ``kicad_mcp.pin_functions/1`` table with that XML, pin
by pin and function by function, and names each disagreement.

Pins are matched by PAD (``PA9``), as ``check_pinmux`` matches any table that
is not the symbol's own; the extracted pin NUMBER is then compared with the
XML ``Position`` separately.

Two vocabularies are scored, because they matter differently:

``serial``  the UART / USART / LPUART / I2C / SPI signals ``check_pinmux``
            reads (via :func:`kicad_mcp.firmware.pinmux._parse_function`),
            keyed ``(word, instance, signal)`` — spelling cannot differ, so a
            disagreement is a real one. An invented pair HERE is the failure
            that turns a real violation into a pass.
``all``     every function, after the light spelling canonicalisation in
            :func:`canonical` (``ADC12_IN5`` → ``ADC1_IN5`` + ``ADC2_IN5``,
            the ``SYS_`` / ``RCC_`` prefixes ST's tool adds). Residual
            mismatches here can be spelling, so it is reported, not gated.

Error kinds (each disagreement gets exactly one):

``pin_missing``       an XML pad with functions is absent from the extraction
                      (``page_miss`` instead when the pad's name does not
                      occur on any page the finder sliced)
``missed_function``   the pin is there, a function of it is not (a skipped
                      AF column / additional-function cell)
``wrong_pin``         an extracted function the XML puts on a DIFFERENT pad
                      of this part (a shifted row / neighbour's cell)
``instance_not_in_package`` an extracted function of a peripheral instance
                      this package does not have (``USART3_TX`` on a WLCSP36
                      whose ``<IP>`` list has no USART3): the die-level AF
                      table prints it, the part cannot use it
``invented``          an extracted function the XML has on no pad at all
``pad_not_in_package`` an extracted pad this package does not have
``wrong_number``      the pad is right, its pin number is not the XML's
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from silkroute.firmware.firmware.pinmux import _parse_function
from silkroute.parts.firmware import pin_functions as PF

__all__ = ["canonical", "score_extraction", "serial_keys"]

_ADC_MULTI = re.compile(r"ADC(\d{2,3})_(IN[NP]?\d+)")
_ST_PREFIX = re.compile(r"^(?:SYS|RCC)_")
_RTS_DE = re.compile(r"(.+)_RTS_DE(?:_CK)?")
# Not a pin function, or not one a datasheet AF table prints: every STM32
# AF15 is EVENTOUT (the XML leaves it out), and ``ADCx_EXTIy`` is a trigger
# line ST's tool lists per pad.
_DROP = re.compile(r"EVENTOUT|(?:ADC|DAC)\d*_EXTI\d+")
# The same signal, spelled two ways by the datasheet and by ST's tool.
_ALIAS = {"TRACESWO": "SWO", "TRACECK": "TRACECLK", "NJTRST": "JTRST",
          "USB_CRS_SYNC": "CRS_SYNC", "MCO1": "MCO_1", "MCO2": "MCO_2"}
# Regex rewrites, datasheet spelling -> ST-tool spelling, applied in order.
_REWRITE = ((re.compile(r"USB_(OTG_.*)"), r"\1"),
            (re.compile(r"ETH_R?MII_(.*)"), r"ETH_\1"),
            (re.compile(r"ETH_(TX|RX)_D(\d)"), r"ETH_\1D\2"),
            (re.compile(r"I2S(\d)EXT_(.*)"), r"I2S\1_EXT_\2"))
# One printed cell that ST's tool lists as two signals.
_SPLIT = ((re.compile(r"(TIM\d+)_(CH\d+)_ETR"), (r"\1_\2", r"\1_ETR")),
          (re.compile(r"RTC_OUT\d?"), ("RTC_OUT_ALARM", "RTC_OUT_CALIB")))


def canonical(fn: str) -> set[str]:
    """Spelling-normalised names of one function cell. ``a/b`` is two."""
    out: set[str] = set()
    for raw in re.split(r"\s*/\s*", (fn or "").upper()):
        out |= _canonical_one(_ST_PREFIX.sub("", re.sub(r"\s+", "", raw)))
    return out


def _canonical_one(part: str) -> set[str]:
    if not part or _DROP.fullmatch(part):
        return set()
    m = _ADC_MULTI.fullmatch(part)
    if m:
        return {f"ADC{d}_{m.group(2)}" for d in m.group(1)}
    m = _RTS_DE.fullmatch(part)
    if m:
        return {f"{m.group(1)}_RTS", f"{m.group(1)}_DE"}
    for rx, repl in _REWRITE:
        if rx.fullmatch(part):
            part = rx.sub(repl, part)
    for rx, reps in _SPLIT:
        m = rx.fullmatch(part)
        if m:
            return {m.expand(r) for r in reps}
    # ``JTMS-SWDIO`` is one pad's two debug roles, printed ``JTMS/SWDIO``
    pieces = part.split("-") if "-" in part and "_" not in part else [part]
    return {_ALIAS.get(p, p) for p in pieces}


def serial_keys(fn: str) -> set[str]:
    """The ``check_pinmux`` reading of a function name, as ``USART1_TX``-style
    keys (word + instance + signal); empty for a non-serial function."""
    keys = set()
    for name in canonical(fn):
        for p in _parse_function(name):
            inst = "" if p["instance"] is None else str(p["instance"])
            keys.add(f"{p['word']}{inst}_{p['signal'].upper()}")
    return keys


def _pad(name: str) -> str | None:
    keys = sorted(k for k in PF.pad_keys(name) if PF._PAD.fullmatch(k))
    return keys[0] if keys else None


def _pairs(entries: list[dict], reader) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for e in entries:
        pad = _pad(e.get("name") or "")
        if pad is None:
            continue
        slot = out.setdefault(pad, set())
        for fn in e.get("functions") or []:
            slot |= reader(fn)
    return out


def _prf(tp: int, fp: int, fn: int) -> dict:
    return {"true_pos": tp, "false_pos": fp, "false_neg": fn,
            "precision": round(tp / (tp + fp), 4) if tp + fp else None,
            "recall": round(tp / (tp + fn), 4) if tp + fn else None}


_INSTANCE = re.compile(r"((?:LP)?US?ART|I2C|SPI|I2S|TIM|LPTIM|CAN|SAI|ADC|DAC|COMP|OPAMP"
                       r"|SDMMC|SDIO|SWPMI|DFSDM)(\d+)_")


def _ip_instances(xml_path: Path | str) -> set[str]:
    """The peripheral instances ST's tool lists for this exact package
    (``<IP InstanceName="USART2"/>``) — a small package drops whole
    instances that the die-level datasheet AF table still prints."""
    root = ET.parse(str(xml_path)).getroot()
    return {ip.get("InstanceName", "").upper() for ip in root
            if ip.tag.rsplit("}", 1)[-1] == "IP"}


def _score_vocab(truth: dict[str, set[str]], got: dict[str, set[str]],
                 sliced_text: str | None, instances: set[str]) -> dict:
    where: dict[str, set[str]] = {}
    for pad, fns in truth.items():
        for f in fns:
            where.setdefault(f, set()).add(pad)
    kinds: dict[str, list[str]] = {k: [] for k in (
        "pin_missing", "page_miss", "missed_function", "wrong_pin",
        "instance_not_in_package", "invented", "pad_not_in_package")}
    tp = fp = fn = 0
    for pad, fns in sorted(truth.items()):
        if not fns:
            continue
        have = got.get(pad)
        if have is None:
            kind = ("page_miss" if sliced_text is not None
                    and not re.search(rf"\b{pad}\b", sliced_text) else "pin_missing")
            kinds[kind] += [f"{pad}:{f}" for f in sorted(fns)]
            fn += len(fns)
            continue
        tp += len(fns & have)
        miss = fns - have
        fn += len(miss)
        kinds["missed_function"] += [f"{pad}:{f}" for f in sorted(miss)]
    for pad, fns in sorted(got.items()):
        extra = fns - truth.get(pad, set())
        if not extra:
            continue
        fp += len(extra)
        for f in sorted(extra):
            if pad not in truth:
                kinds["pad_not_in_package"].append(f"{pad}:{f}")
            elif f in where:
                kinds["wrong_pin"].append(f"{pad}:{f} (XML: {','.join(sorted(where[f]))})")
            elif (m := _INSTANCE.match(f)) and instances \
                    and f"{m.group(1)}{m.group(2)}" not in instances:
                kinds["instance_not_in_package"].append(f"{pad}:{f}")
            else:
                kinds["invented"].append(f"{pad}:{f}")
    return {**_prf(tp, fp, fn),
            "error_counts": {k: len(v) for k, v in kinds.items()},
            "errors": kinds}


def score_extraction(extracted: PF.PinFunctionTable | list[dict],
                     xml_path: Path | str | PF.PinFunctionTable,
                     sliced_text: str | None = None) -> dict:
    """Score an extraction against an ``STM32_open_pin_data`` XML — or, for
    a part with no such file, against a trusted table (RP2040's built-in
    one, SR-2667), which has no package instance list to consult.

    ``extracted`` is a table or its ``entries``; ``sliced_text`` is the text
    layer of the pages the finder sent (to tell a page-finder miss from a
    pin the model skipped), or ``None`` when unknown."""
    if isinstance(xml_path, PF.PinFunctionTable):
        truth_t, instances = xml_path, set()
    else:
        truth_t, instances = PF.load_stm32_open_pin_data(xml_path), _ip_instances(xml_path)
    entries = extracted.entries if isinstance(extracted, PF.PinFunctionTable) else extracted
    truth_pads = {p for e in truth_t.entries if (p := _pad(e["name"]))}
    gpio_truth = {p for e in truth_t.entries if (p := _pad(e["name"])) and e["functions"]}
    got_pads = {p for e in entries if (p := _pad(e.get("name") or ""))}
    pos = {}
    for e in truth_t.entries:
        p = _pad(e["name"])
        if p:
            pos.setdefault(p, str(e["number"]))
    wrong_number = sorted(
        f"{p}: extracted {e.get('number')!r}, XML {pos[p]!r}"
        for e in entries if (p := _pad(e.get("name") or "")) in pos
        and str(e.get("number") or "").strip() != pos[p])
    return {
        "part": truth_t.part,
        "xml": Path(truth_t.file).name if truth_t.file else truth_t.kind,
        "pins": {"xml_pads": len(truth_pads), "xml_pads_with_functions": len(gpio_truth),
                 "extracted_pads": len(got_pads),
                 "covered": len(gpio_truth & got_pads),
                 "coverage": round(len(gpio_truth & got_pads) / len(gpio_truth), 4)
                 if gpio_truth else None,
                 "pads_not_in_package": sorted(got_pads - truth_pads),
                 "wrong_number": wrong_number},
        "serial": _score_vocab(_pairs(truth_t.entries, serial_keys),
                               _pairs(entries, serial_keys), sliced_text, instances),
        "all": _score_vocab(_pairs(truth_t.entries, canonical),
                            _pairs(entries, canonical), sliced_text, instances),
    }
