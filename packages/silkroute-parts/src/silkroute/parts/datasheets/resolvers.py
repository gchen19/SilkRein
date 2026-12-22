"""Per-manufacturer URL pattern resolvers.

Each resolver takes a part number + manufacturer string and returns a best-
guess PDF URL (or ``None`` if it can't guess). Guesses aren't verified here;
the fetcher validates with an HTTP HEAD / GET and surfaces 404s as failures.

The rules are empirical — each vendor has a *mostly* predictable datasheet
URL pattern with a long tail of edge cases. We cover the 80% happy path and
fall through cleanly for the 20% that require a login, archive dive, or
document-id lookup.

Add new vendors to ``MANUFACTURER_RESOLVERS`` by key; matching is case-
insensitive and substring-based so ``"Texas Instruments"`` / ``"TI"`` /
``"ti inc"`` all hit the TI resolver.
"""
from __future__ import annotations

import re
from typing import Callable, Optional

ResolverFn = Callable[[str], Optional[str]]


# --- vendor resolvers --------------------------------------------------------

#: The letters of a TI package code with its reel suffix: DBVR, PWR, RGTR, DR.
_TI_PACKAGE = re.compile(r"[DKNPRYZ][A-Z]{0,2}[RT]?(?:Q1)?")
_TI_LDO = re.compile(r"(T(?:PS|LV)7[A-Z]?\d{2})\d{2}(P?)")


def splits_a_package(name: str, partno: str) -> bool:
    """Does ``name`` end inside the package code of ``partno``? TPS2553D of
    TPS2553DBVR does: that D is not the revision of the other part, TPS2553D."""
    letters = re.search(r"[A-Z]*$", name).group()
    return bool(letters) and bool(_TI_PACKAGE.fullmatch(letters + partno[len(name):]))


def ti_ldo_families(partno: str) -> list[str]:
    """A fixed-output TI LDO's families: the two digits after one are the voltage, and
    one datasheet covers them all (TLV75533PDBVR in tlv755p.pdf, TPS7A2033 in
    tps7a20.pdf). Empty for any other part."""
    m = _TI_LDO.match(partno)
    return list(dict.fromkeys((m.group(1) + m.group(2), m.group(1)))) if m else []


def _ti_candidates(partno: str) -> list[str]:
    """Texas Instruments — produce candidate URLs, most-likely first.

    TI datasheet URLs key off ``<base>.pdf`` where ``<base>`` is the base
    part number stripped of package / temperature / reel suffixes. There's
    no perfectly-mechanical boundary between "base" and "suffix", so we
    emit several candidates covering the common stripping depths and let
    the fetcher take the first 200 response:

    * Full lowercased part (``sn74lvc245apwr.pdf``) — rarely exists, but
      free to try first.
    * Strip trailing ``R`` if present (``sn74lvc245apw.pdf``).
    * Strip the final 1–5 uppercase letters (package codes like ``PWR``,
      ``PW``, ``N``, ``DBV``, ``DGS``). A slug that keeps the first letter of
      a package code comes last: ``tps2553d.pdf`` is another part's.
    * Bare first-block base (``LM358``, ``NE555``, ``SN7400``) — the
      letters-then-digits prefix.
    * An LDO's family without its two voltage digits (``tlv755p.pdf``).

    Dedup while preserving order. The fetcher calls :func:`fetch_first`
    which stops at the first success.
    """
    up = partno.upper().strip()
    if not up:
        return []
    slugs: list[str] = []
    add = slugs.append

    # 1. Full part as-is.
    add(up)
    # 2. Strip trailing "R" (reel) if present.
    if up.endswith("R") and len(up) > 4:
        add(up[:-1])
    # 3. Progressively strip 1..5 trailing uppercase letters (package codes).
    #    Stops once the trailing char is a digit.
    stripped = up
    for _ in range(5):
        m = re.match(r"^(.*?)([A-Z])$", stripped)
        if not m or not m.group(1) or m.group(1)[-1].isdigit() is False and not m.group(1)[-1].isalpha():
            break
        stripped = m.group(1)
        # Only queue if the result still ends in digit+optional revision letter.
        if re.search(r"\d[A-Z]?$", stripped):
            add(stripped)
    # 4. Bare family: letters + digits + optional revision.
    m = re.match(r"^([A-Z]+\d+[A-Z]?)", up)
    if m:
        add(m.group(1))
    # 5. Strip revision letter off the bare family.
    m = re.match(r"^([A-Z]+\d+)[A-Z]", up)
    if m:
        add(m.group(1))
    # 6. Fixed-output LDO.
    slugs += ti_ldo_families(up)
    slugs.sort(key=lambda s: splits_a_package(s, up))
    return [f"https://www.ti.com/lit/ds/symlink/{s.lower()}.pdf" for s in dict.fromkeys(slugs)]


def _ti(partno: str) -> Optional[str]:
    """Shim: return the primary TI candidate (caller resolves alternates)."""
    cands = _ti_candidates(partno)
    return cands[0] if cands else None


def _stm_candidates(partno: str) -> list[str]:
    """STMicroelectronics — candidate URLs, most-likely first.

    STM32 datasheets are typically filed under the family's *highest-
    flash* variant (e.g. STM32F405/407 are both in ``stm32f407vg.pdf``
    since VG has 1 MB flash). Without an exhaustive family table, emit
    several normalizations and let the fetcher find the live one.
    """
    up = partno.upper().strip()
    if not up:
        return []
    out: list[str] = []

    def add(slug: str) -> None:
        slug = slug.lower()
        url = f"https://www.st.com/resource/en/datasheet/{slug}.pdf"
        if url not in out:
            out.append(url)

    # 1. Full part.
    add(up)
    # 2. STM32 pattern: STM32<series><pincount><flash>[speed][temp]
    #    STM32F407VET6 → pincount=V, flash=E, speed=T, temp=6.
    #    Canonical datasheet name is family+pincount+flash (STM32F407VE).
    m = re.match(r"^(STM32[A-Z]+\d+[A-Z])([A-Z0-9])", up)
    if m:
        pincount_family = m.group(1)       # STM32F407V
        flash = m.group(2)                 # E
        add(pincount_family + flash)       # STM32F407VE
        # Flash-upgrade variants: ST often only publishes the largest-flash
        # datasheet per family (e.g. 407VG covers 405RG + 407VE + 407VG).
        for upgrade in ("G", "C", "B", "E", "8"):
            if upgrade != flash:
                add(pincount_family + upgrade)
    # 3. Bare family + pincount only: STM32F407V.
    m = re.match(r"^(STM32[A-Z]+\d+[A-Z])", up)
    if m:
        add(m.group(1))
    # 4. Bare family: STM32F407.
    m = re.match(r"^(STM32[A-Z]+\d+)", up)
    if m:
        add(m.group(1))
    # 5. Non-STM32: strip one trailing letter (M27C256B → m27c256).
    if not up.startswith("STM32") and re.match(r"^.+[A-Z]$", up):
        add(up[:-1])
    return out


def _stm(partno: str) -> Optional[str]:
    """Shim: return primary STM candidate."""
    cands = _stm_candidates(partno)
    return cands[0] if cands else None


def _onsemi(partno: str) -> Optional[str]:
    """ON Semi / onsemi — ``https://www.onsemi.com/pdf/datasheet/<lower>-d.pdf``.

    All ON Semi datasheet filenames suffix with ``-d``. ``2N3904`` →
    ``2n3904-d.pdf``; ``MMBT3904LT1`` → ``mmbt3904lt1-d.pdf`` (suffix
    preserved — ON Semi keys these per-package).
    """
    up = partno.upper().strip()
    slug = re.sub(r'[^A-Z0-9]', '', up).lower()
    if not slug:
        return None
    return f"https://www.onsemi.com/pdf/datasheet/{slug}-d.pdf"


def _nxp(partno: str) -> Optional[str]:
    """NXP — ``https://www.nxp.com/docs/en/data-sheet/<partno>.pdf``.

    Part numbers are used directly with preserved case. ``MIMXRT1062DVL6A``
    stays ``MIMXRT1062DVL6A.pdf`` — NXP URLs are case-sensitive on the
    product code portion.
    """
    slug = re.sub(r'[^A-Za-z0-9]', '', partno)
    if not slug:
        return None
    return f"https://www.nxp.com/docs/en/data-sheet/{slug.upper()}.pdf"


def _diodes(partno: str) -> Optional[str]:
    """Diodes Incorporated — ``https://www.diodes.com/assets/Datasheets/<partno>.pdf``.

    Part numbers preserved as-is (case-sensitive on the server). Used for
    MMBT3904 / AP-series / DMN/DMP MOSFETs.
    """
    slug = re.sub(r'[^A-Za-z0-9]', '', partno).upper()
    if not slug:
        return None
    return f"https://www.diodes.com/assets/Datasheets/{slug}.pdf"


def _xilinx(partno: str) -> Optional[str]:
    """AMD / Xilinx — family-level datasheet via ``docs.amd.com``.

    Xilinx serialises datasheets under document IDs (``ds181`` for
    Artix-7), not part numbers, so the finest resolution we can reach is
    the *family* data sheet keyed off the ``XC`` orderable-part prefix.
    The prefix table below is ordered most-specific-first so UltraScale+
    parts (a trailing ``P`` on the array-size field, e.g. ``XCKU5P``) and
    Zynq RFSoC parts (a ``DR`` array-size suffix, e.g. ``XCZU28DR``) win
    over the bare UltraScale / Zynq prefixes they'd otherwise shadow.

    Returns ``None`` for an unrecognised prefix so the caller can flag the
    part for manual URL entry. The ``docs.amd.com`` viewer link isn't a
    raw PDF, so the fetcher's magic-byte check will reject it — this is a
    *pointer* for the agent, matching the pre-existing 7-series behaviour.
    """
    up = partno.upper().strip()
    if not up:
        return None
    # (prefix-regex, docs.amd.com slug). Document IDs verified against the
    # AMD documentation portal; extend as new families are encountered.
    families: list[tuple[str, str]] = [
        # --- Zynq UltraScale+ (RFSoC before MPSoC — 'DR' array-size) -----
        (r"^XCZU\d+DR", "ds889_Zynq_UltraScale_Plus_RFSoC_Data_Sheet"),
        (r"^XCZU",      "ds891_Zynq_UltraScale_Plus_MPSoC_Data_Sheet"),
        # --- UltraScale+ (trailing 'P') before plain UltraScale ----------
        (r"^XCKU\d+P",  "ds922_Kintex_UltraScale_Plus_Data_Sheet"),
        (r"^XCVU\d+P",  "ds923_Virtex_UltraScale_Plus_Data_Sheet"),
        (r"^XCAU",      "ds1010_Artix_UltraScale_Plus_Data_Sheet"),
        # --- UltraScale --------------------------------------------------
        (r"^XCKU",      "ds892_Kintex_UltraScale_Data_Sheet"),
        (r"^XCVU",      "ds893_Virtex_UltraScale_Data_Sheet"),
        # --- 7 series ----------------------------------------------------
        (r"^XC7A",      "ds181_Artix_7_Data_Sheet"),
        (r"^XC7K",      "ds182_Kintex_7_Data_Sheet"),
        (r"^XC7V",      "ds183_Virtex_7_Data_Sheet"),
        (r"^XC7Z",      "ds187_Zynq_7000_Data_Sheet"),
        (r"^XC7S",      "ds180_7Series_Overview"),
        # --- 6 series ----------------------------------------------------
        (r"^XC6S",      "ds160_Spartan_6_Family_Overview"),
        (r"^XC6V",      "ds150_Virtex_6_Family_Overview"),
        # --- 5 / 4 / 3 series (legacy but still specced) ------------------
        (r"^XC5V",      "ds100_Virtex_5_Family_Overview"),
        (r"^XC4V",      "ds112_Virtex_4_Data_Sheet"),
        (r"^XC3S",      "ds099_Spartan_3_Data_Sheet"),
    ]
    for pat, slug in families:
        if re.match(pat, up):
            return f"https://docs.amd.com/v/u/en-US/{slug}"
    return None


def _microchip_candidates(partno: str) -> list[str]:
    """Microchip (incl. legacy Atmel) — candidate URLs, most-likely first.

    Microchip's newer datasheets live under opaque ``aemDocuments`` paths
    whose department code (``en/DeviceDoc``, ``documents/OTH/...``) can't
    be derived from the part number. Its *classic*, part-named host —
    ``ww1.microchip.com/downloads/en/DeviceDoc/<name>.pdf`` — is still
    live for a large slice of the catalogue and is the one we can guess,
    so we emit a spread over it:

    * Full orderable part with any ``/`` package separator normalised to
      ``-`` (``PIC16F877A-I/P`` → ``PIC16F877A-I-P``).
    * Base part with the package / temperature / speed suffix stripped at
      the first ``-`` or ``/`` (``ATmega328P-PU`` → ``ATmega328P``).
    * Lower-cased base — filenames are inconsistently cased on the server.

    Atmel-legacy families (``ATmega``/``ATtiny``/``ATSAM``/``ATxmega``)
    migrated to this same host after the 2016 acquisition, so they need no
    special casing. Unresolvable candidates 404 and the fetcher moves on.
    """
    up = partno.upper().strip()
    if not up:
        return []
    out: list[str] = []

    def add(name: str) -> None:
        name = name.strip("-")
        if not name:
            return
        url = f"https://ww1.microchip.com/downloads/en/DeviceDoc/{name}.pdf"
        if url not in out:
            out.append(url)

    base = re.split(r"[-/]", up, maxsplit=1)[0]   # drop package/temp suffix
    add(up.replace("/", "-"))                     # full part, slashes → dashes
    add(base)                                     # bare family, upper
    add(base.lower())                             # bare family, lower
    return out


def _microchip(partno: str) -> Optional[str]:
    """Shim: return the primary Microchip candidate (caller resolves alternates)."""
    cands = _microchip_candidates(partno)
    return cands[0] if cands else None


def _analog(partno: str) -> Optional[str]:
    """Analog Devices — ``https://www.analog.com/media/en/technical-documentation/data-sheets/<partno>.pdf``.

    Part-number keyed, case-preserving. ``AD8421`` → ``AD8421.pdf``;
    ``LTC3864`` (Linear Tech acquired) → ``LTC3864.pdf``.
    """
    slug = re.sub(r'[^A-Za-z0-9]', '', partno)
    if not slug:
        return None
    return (
        "https://www.analog.com/media/en/technical-documentation/"
        f"data-sheets/{slug.upper()}.pdf"
    )


def _infineon_candidates(partno: str) -> list[str]:
    """Infineon — candidate URLs, most-likely first.

    Infineon serves PDFs from its ``dgdl`` assets host with the part name
    embedded but a *document revision* pinned into the filename
    (``-v01_00-``, ``-v02_05-`` …). The revision can't be derived from the
    part number, so we can't produce one canonical URL — instead we spread
    over the handful of revisions that cover the vast majority of live
    documents, plus both the modern ``-DataSheet-`` and legacy ``-DS-``
    filename infixes:

    ``https://www.infineon.com/dgdl/Infineon-<PART>-DataSheet-v<NN>_<MM>-EN.pdf``

    The fetcher tries them in order and takes the first that returns real
    PDF bytes; the misses 404 harmlessly. Covers MOSFETs (``IRF``/``IRL``/
    ``BSC``/``BSS``/``IPT``), gate drivers, ``BTS`` high-side switches and
    ``TLE``/``TLS`` automotive parts uniformly — no per-family table needed.
    """
    up = partno.upper().strip()
    slug = re.sub(r"[^A-Z0-9]", "", up)
    if not slug:
        return []
    out: list[str] = []
    # Revisions ordered by empirical hit-rate; v01_00 is the initial release
    # every part has at publication time.
    revisions = ("v01_00", "v02_00", "v02_05", "v01_01", "v03_00")
    for infix in ("DataSheet", "DS"):
        for rev in revisions:
            url = (
                f"https://www.infineon.com/dgdl/"
                f"Infineon-{slug}-{infix}-{rev}-EN.pdf"
            )
            if url not in out:
                out.append(url)
    return out


def _infineon(partno: str) -> Optional[str]:
    """Shim: return the primary Infineon candidate (caller resolves alternates)."""
    cands = _infineon_candidates(partno)
    return cands[0] if cands else None


# --- wireless / radio silicon vendors ---------------------------------------
#
# The RF-connectivity vendors (BLE / Wi-Fi / cellular / LoRa / GNSS) added for
# the wireless part-selection work. Two have a derivable raw-PDF pattern
# (Espressif, Silicon Labs); Nordic serves versioned docs so we emit a product-
# page *pointer* (AMD/Xilinx precedent — HTML, rejected by the fetcher's magic-
# byte check → deliberate LCSC/EasyEDA fallback). u-blox / Ambiq / Qualcomm /
# Semtech have no derivable URL pattern: they get manufacturer *inference*
# (``PREFIX_MANUFACTURERS`` in generate_part) so the pipeline reaches the LCSC/
# EasyEDA tier on purpose, but no resolver here. STM32WB/WL/WBA already resolve
# through ``_stm`` (the ``STM`` prefix), so they need no addition.


def _espressif_candidates(partno: str) -> list[str]:
    """Espressif — ``.../documentation/<slug>_datasheet_en.pdf``.

    Espressif keys data sheets by the lower-cased product slug with a
    ``_datasheet_en`` suffix: ``ESP32`` → ``esp32_datasheet_en.pdf``,
    ``ESP32-C6`` → ``esp32-c6_datasheet_en.pdf``, ``ESP8266EX`` →
    ``esp8266ex_datasheet_en.pdf``. For a *module* part number
    (``ESP32-C6-WROOM-1``) we also emit the base-chip slug (``esp32-c6``),
    since the chip data sheet is the useful one when the module PDF 404s.
    """
    up = partno.upper().strip()
    if not up:
        return []
    base = "https://www.espressif.com/sites/default/files/documentation/"
    slug = re.sub(r"[^A-Z0-9-]", "", up).lower()
    out: list[str] = []

    def add(s: str) -> None:
        if not s:
            return
        url = f"{base}{s}_datasheet_en.pdf"
        if url not in out:
            out.append(url)

    add(slug)
    parts = slug.split("-")
    if len(parts) > 2:            # esp32-c6 from esp32-c6-wroom-1
        add("-".join(parts[:2]))
    return out


def _espressif(partno: str) -> Optional[str]:
    """Shim: primary Espressif candidate (caller resolves alternates)."""
    cands = _espressif_candidates(partno)
    return cands[0] if cands else None


def _silabs_candidates(partno: str) -> list[str]:
    """Silicon Labs — ``.../data-sheets/<slug>-datasheet.pdf``.

    Silicon Labs mostly keys data sheets by lower-cased part with a
    ``-datasheet`` suffix (``EFR32MG24`` → ``efr32mg24-datasheet.pdf``). For
    a fully-specified orderable (``EFR32MG24B220F1536IM48``) we also emit the
    base-family slug (``efr32mg24``). Ordering/interface parts (CP2102,
    Si5351) carry inconsistent revision suffixes we can't derive — those 404
    and the caller falls through to the LCSC/EasyEDA tier.
    """
    up = partno.upper().strip()
    if not up:
        return []
    base = "https://www.silabs.com/documents/public/data-sheets/"
    slug = re.sub(r"[^A-Z0-9]", "", up).lower()
    out: list[str] = []

    def add(s: str) -> None:
        if not s:
            return
        url = f"{base}{s}-datasheet.pdf"
        if url not in out:
            out.append(url)

    add(slug)
    m = re.match(r"^(ef[rm]\d{2}[a-z]{2}\d+)", slug)   # efr32mg24 core family
    if m and m.group(1) != slug:
        add(m.group(1))
    return out


def _silabs(partno: str) -> Optional[str]:
    """Shim: primary Silicon Labs candidate (caller resolves alternates)."""
    cands = _silabs_candidates(partno)
    return cands[0] if cands else None


def _nordic(partno: str) -> Optional[str]:
    """Nordic Semiconductor — product-page *pointer* (not a raw PDF).

    Nordic serves product specifications from versioned docs URLs
    (``docs.nordicsemi.com/bundle/ps_<part>/...``) whose version can't be
    derived from the part number, so the finest stable target is the product
    landing page. Like the AMD/Xilinx resolver this is a *pointer* for the
    agent — the fetcher's magic-byte check rejects the HTML and
    ``generate_part`` falls through to the LCSC/EasyEDA tier (Nordic parts are
    well-covered there). ``None`` for a non-Nordic-looking part number.
    """
    up = partno.upper().strip()
    m = re.match(r"^(N?RF\d+|NPM\d+)", up)
    if not m:
        return None
    return f"https://www.nordicsemi.com/Products/{m.group(1)}"


# --- manufacturer matching --------------------------------------------------


# Keys are lowercase substrings the meta.json 'manufacturer' field should
# contain. Substring matching handles the "Motorola (orig) / ON Semi" case
# where the current supplier is what we care about. Order matters: first
# match wins, so the more-specific key goes first (e.g. 'ti' before 'st'
# since both substrings could appear in verbose manufacturer strings).
MANUFACTURER_RESOLVERS: list[tuple[str, ResolverFn]] = [
    ("texas instruments", _ti),
    (" ti ", _ti),
    ("/ ti", _ti),
    ("ti / ", _ti),
    ("stmicroelectronics", _stm),
    ("/ st", _stm),
    ("st / ", _stm),
    ("on semi", _onsemi),
    ("onsemi", _onsemi),
    ("nxp", _nxp),
    ("diodes", _diodes),
    ("xilinx", _xilinx),
    ("amd /", _xilinx),
    ("microchip", _microchip),
    ("atmel", _microchip),  # Atmel acquired by Microchip; same download host
    ("analog devices", _analog),
    ("linear tech", _analog),
    ("infineon", _infineon),
    # --- wireless / radio silicon ---
    ("espressif", _espressif),
    ("silicon labs", _silabs),
    ("silabs", _silabs),
    ("nordic", _nordic),
]


def resolve(part_number: str, manufacturer: str) -> list[str]:
    """Return candidate datasheet URLs for a part, ordered most-likely first.

    Empty list = no resolver matched. Caller should flag the part as
    needing manual URL + PDF drop. Caller may also try each URL in order
    and accept the first 200.
    """
    if not part_number or not manufacturer:
        return []
    mfg = " " + manufacturer.lower() + " "  # pad so substring matches hit word edges
    for needle, fn in MANUFACTURER_RESOLVERS:
        if needle in mfg:
            if fn is _ti:
                return _ti_candidates(part_number)
            if fn is _stm:
                return _stm_candidates(part_number)
            if fn is _microchip:
                return _microchip_candidates(part_number)
            if fn is _infineon:
                return _infineon_candidates(part_number)
            if fn is _espressif:
                return _espressif_candidates(part_number)
            if fn is _silabs:
                return _silabs_candidates(part_number)
            primary = fn(part_number)
            return [primary] if primary else []
    return []
