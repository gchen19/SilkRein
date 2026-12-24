"""Is what follows a base part number only its order code? (#695)

A datasheet table saved for ``LM358`` is the table of the ``LM358DR``: ``DR`` is an
SO-8 on a reel. It is not known to be that of the ``LM358B`` (another die), and
``TPS5430`` has nothing to do with the ``TPS54302``. A common beginning cannot tell
these apart, so what is left over is read here with the vendors' own conventions.

:func:`order_suffix` accepts a remainder only when one vendor's rule explains all of it
as temperature grade + package + reel + finish. Everything else is unknown, and the
caller says so: a wrong "same part" puts another die's limits on a part, a wrong
"unknown" asks for one alias.

Conventions encoded, each tied to the numbers it is used for:

* **TI**: package codes (``DBV``, ``PW``, ``RGE`` ...), reel ``R`` / ``T``, finish
  ``E4`` / ``G4``, the grades ``C`` ``I`` ``Q``, and ``AI`` of op-amps, current-sense
  amplifiers and temperature sensors. One-letter packages only on the older catalogue
  numbers: the P of ``TPS61235P`` and the D of ``TPS2553D`` are revisions.
* **National** (now TI): ``M``, ``MM``, ``MF`` ... with ``X`` for the reel, only before
  ``/NOPB``: the M of a plain ``LM317M`` is a smaller regulator.
* **onsemi**: packages closed by the lead-free ``G`` (``DR2G``, ``NG``), and ``LT1G``.
* **ST**: ``DT``, ``N``, ``PT``, ``ST``, ``ILT`` on op-amps and regulators; package and
  temperature digit of an ``STM32`` whose number is complete up to its flash size.
* **Microchip**: ``T-I/SN``; Atmel's ``-AU``, ``-PU``, ``-MUR``.
* **Analog Devices**: ``ARZ-REEL7``; **Linear**: ``EMS8E#TRPBF``; **Maxim**: ``ESA+T``.
* **NXP / Nexperia**: ``D,118``, and the bare package of a ``74`` logic part.
* **Any vendor**: tape and finish codes that stand apart (``-TR``, ``#PBF``, ``-7-F``).

Left unknown on purpose: revision letters (``A``, ``B``, ``L``), output voltages
(``-3.3``), ``-Q1`` (TI gives the automotive part a datasheet of its own), speed grades,
and every vendor not in the list.
"""
from __future__ import annotations

import re
from typing import NamedTuple

__all__ = ["another_number", "order_suffix"]


class _Rule(NamedTuple):
    """``suffix`` explains what follows a number that ``stem`` finds."""

    vendor: str
    stem: re.Pattern[str]
    suffix: re.Pattern[str]


def _rule(vendor: str, stem: str, suffix: str) -> _Rule:
    return _Rule(vendor, re.compile(stem), re.compile(suffix, re.VERBOSE))


# TI codes that KiCad's symbol and footprint names use, and those of parts in this
# repository. A code that is missing here only makes its part "unknown".
_TI_LONG = (
    "DAD|DBQ|DBT|DBV|DBZ|DCK|DCN|DCT|DCU|DCY|DDA|DDC|DDF|DDW|DGG|DGK|DGN|DGQ|DGS|DGV|DKD|"
    "DLC|DLH|DPW|DPY|DQC|DQE|DQK|DQN|DQX|DRB|DRC|DRL|DRT|DRV|DRX|DRY|DSC|DSE|DSG|DSK|DSQ|"
    "DWP|DYY|KCS|KTT|KVU|PAP|PFB|PHP|PWP|RDA|RDX|REE|RGC|RGE|RGP|RGT|RGV|RGW|RGY|RGZ|RHA|"
    "RHB|RHD|RHF|RHH|RHL|RJE|RJK|RMG|RMQ|RNH|RNM|RNN|RNP|RNQ|RNS|RNX|RPU|RQM|RRW|RSA|RSE|RSL|RSM|RSN|RSW|"
    "RTE|RTW|RTY|RUG|RUK|RUM|RUN|RUT|RVA|RVC|RVE|RWH|RWL|RWU|RYK|YBG|YFF|YFP|YKA|YZF|YZP|YZT|ZXU")
_TI_SHORT = "DB|DL|DW|JG|KC|LP|NS|PS|PW"
_TI_REEL = r"[RT]?(?:[EG][34])?"
# numbers old enough to come in a DIP, where one letter is a package
_CATALOGUE = (r"^(?:LMV?[1-4]\d\d(?!\d)|LM(?:29|33|39)\d\d|TL[04-7]\d|TLC\d|TLV2\d|NE\d|S[AE]\d|"
              r"LF\d|MC\d|RC\d|UA\d|UCC?\d|ULN\d|SN\d)\w*$")

_RULES = (
    _rule("TI", r"^(?:TPS|TLV|TL|TLC|LM|LMV|LMC|LMR|LMH|LP|OPA|INA|TMP|REF|SN|NE|SE|SA|UA|UC|UCC|"
                r"ULN|BQ|DRV|ADS|DAC|TXB|TXS|TXU|TCA|PCA|PCF|THS|ISO|TS|CD|MC|LF|RC|"
                r"CSD|TRS|TPD|MAX)\d",
          rf"(?:(?:{_TI_LONG}|{_TI_SHORT}){_TI_REEL} | D[RT](?:[EG][34])?)"),
    _rule("TI", r"^(?:TLV|TL|TLC|LM|LMV|LMC|OPA|INA|TMP|REF|SN|NE|SE|SA|UA|UC|UCC|"
                r"ADS|MC|LF|CD|MAX)\d",
          rf"[CIQ](?:{_TI_LONG}|{_TI_SHORT}|D){_TI_REEL}"),
    _rule("TI", r"^(?:OPA|INA|TMP)\d", rf"AI(?:{_TI_LONG}|{_TI_SHORT}|D){_TI_REEL}"),
    _rule("TI", _CATALOGUE, rf"[CI]?[DNP]{_TI_REEL}"),
    _rule("TI", r"^CD(?:4|74)\w*[A-Z]$", r"E|M(?:96)?|(?:PW|NS|D)R?"),
    # the number already ends in its package
    _rule("TI", rf"^(?:TPS|TLV|TL|LMV?|OPA|INA|TMP|REF|SN|NE|BQ|DRV|UA|UCC?)\d\w*"
                rf"(?:{_TI_LONG}|PW|DW|[0-9CI]D)$",
          r"[RT](?:[EG][34])? | [EG]4 | /(?:250|[123]K|2K5)"),
    _rule("National", r"^(?:LM[CHPRV]?|LP|LF|DS|ADC|DAC)\d",
          r"I?(?:M|MA|MM|MT|MTC|MF|MP|MR|MH|MW|M5|M7|N|S|SD|SQ|T|TS|DT)X?/NOPB"),
    _rule("onsemi", r"^(?:LMV?|MC|NC[PSV]|NE|SE|SA|TL|LF|CAT|UC)\d",
          r"[CI]?(?:D|DM|DTB|DW|N|P|LP|T|DT|D2T)(?:R2|R4|RK)?G"),
    _rule("onsemi", r"^(?:MMBT|MMBF|MMBZ|MMSZ|BC|BSS|BAT|BAV|BAS|2N)\d", r"L?T[13]G"),
    _rule("onsemi", r"\d\w*[A-Z]$", r"(?:R2|T1|T3)G"),
    _rule("ST", _CATALOGUE, r"[CI]?(?:DT|PT|ST|N|D)"),
    _rule("ST", r"^(?:LMV|TS[VXZ]?)\d", r"I(?:DT|LT|PT|ST|N|D)"),
    _rule("ST", r"^LM[23][13]7$", r"(?:T|DT|D2T)(?:-TR)?"),
    _rule("ST", r"^STM32[A-Z]{1,2}\w{3}[A-Z][0-9A-Z]$", r"[BFHIKMPTUVY][367](?:TR)?"),
    _rule("ST", r"^(?:STM|STS|LD|LDL|L|M24|M95)\w*\d$", r"TR"),
    _rule("Microchip", r"^(?:MCP|MIC|TC|PIC|DSPIC|2[345](?:LC|AA|FC|CS|C)|93(?:LC|AA|C)|SST)\d",
          r"T?-[CEHIM]/[A-Z][A-Z0-9]{0,2}"),
    _rule("Microchip", r"^AT(?:X?MEGA|TINY|SAM)", r"-(?:A|C|M|P|S|SS|X|Z)[FNU][RT]?"),
    _rule("Analog Devices", r"^AD[AGMPX]?\d",
          r"A?(?:CP|KC|KS|N|R|RD|RJ|RM|RN|RT|RU|RW|UJ)Z?(?:-REEL7?|-RL7?|-R[27])?"),
    _rule("Linear", r"^LT[CM]?\d",
          r"""(?:C|E|H|I|J|MP)(?:DC|DCB|DD|DDB|DE|F|FE|G|GN|MS8?E?|N8?|Q|R|S|S5|S6|S8E?|S16|ST|T7?|TS8|
              UD|UF|UH|UHF|UK|V|Y)(?:\#(?:TRM?|W)?PBF|\#TR)?"""),
    # grade, package, number of pins; one more letter in front is a variant. No R at
    # the end: MAX809MTR is a threshold on a reel
    _rule("Maxim", r"^MAX\d", r"[ACEIMU][A-Z][A-QS-Z](?:[+-]?T|\+)?"),
    _rule("NXP", r"^(?:74|PCA|PCF|TJA|HEF|LM75|NX)",
          r"(?:BQ|BS|D|DB|DC|DP|GF|GM|GV|GW|N|PW|T|TS),\d{3}"),
    _rule("Nexperia", r"^74\w*\d$", r"BQ|D|DB|DC|DP|GV|GW|N|PW"),
    _rule("any", r"\d", r"""
        -TR(?:-?G1)? | TR-?G1 | -REEL(?:7|13)? | -RL7? | -R7 | -TP | T&R | -T&R | \+(?:T(?:&R)?)?
      | /NOPB | \#?(?:TRM?|W)?PBF | \#TR | -?(?:7|13)-F | ,\d{3}
      | -GS(?:08|18) | (?:-T1)?-G?E3(?:/\w{2,3})?"""),
)


def another_number(stem: str, rest: str) -> bool:
    """Does the cut between ``stem`` and ``rest`` fall inside a number? ``TPS5430`` is no
    part of ``TPS54302``. A hyphen before the digits (``LT1763-5``) is no such cut."""
    return stem[-1:].isdigit() and re.match(r"\.?\d", rest) is not None


def order_suffix(stem: str, rest: str) -> str | None:
    """The vendor whose convention explains all of ``rest`` as the order code of the part
    ``stem`` (both as written, in capitals), or ``None``. ``"any"`` for a tape or finish
    code that no vendor owns."""
    plain = re.sub(r"[^A-Z0-9]", "", stem)
    return next((r.vendor for r in _RULES
                 if r.suffix.fullmatch(rest) and r.stem.search(plain)), None)
