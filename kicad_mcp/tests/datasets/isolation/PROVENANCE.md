# Isolation-table extraction goldens — provenance (issue SR-753)

Every `.txt` in this directory is **real `pdftotext -layout` output** from a
datasheet PDF that was actually downloaded from the vendor. Nothing here was
written by hand, summarised by a model, or produced by WebFetch — the standing
rule in this repo is that a fabricated safety number is indistinguishable
downstream from a certified one, and this table is what a mains-adjacent
layout would be justified against.

Each fixture is **page 1 concatenated with the safety/insulation table
page(s)**: page 1 gives `classify_barrier_type` the device family in the
vendor's own words, the table page gives the ratings.

Regenerate with:

```
curl -sL -A 'Mozilla/5.0' -o <part>.pdf '<url>'
pdftotext -layout -f 1 -l 1 <part>.pdf p1.txt
pdftotext -layout -f <A> -l <B> <part>.pdf pt.txt
cat p1.txt pt.txt > <fixture>.txt
```

| fixture | part | vendor | document | URL | pages | PDF sha256 |
|---|---|---|---|---|---|---|
| `ti_iso7741.txt` | ISO7740/ISO7741/ISO7742 | Texas Instruments | SLLSEP4J, rev. Oct 2024 | `https://www.ti.com/lit/ds/symlink/iso7741.pdf` | 1, 9–10 | `b3e1b366fefc496c578675e19dac0c43b42484df341f2f2329a6a0fb97dcca44` |
| `ti_iso1541.txt` | ISO1540/ISO1541 | Texas Instruments | SLLSEB6F, rev. Dec 2022 | `https://www.ti.com/lit/ds/symlink/iso1541.pdf` | 1, 8 | `c04430ef971b89213f97f4c5a09cfea491d3cd15a76d50a057a4ac53b3ea7bc6` |
| `vishay_vom617a.txt` | VOM617A | Vishay Semiconductors | doc 83446, rev. 1.4, 24-Sep-2020 | `https://www.vishay.com/doc?83446` | 1, 4 | `a42f89c04df99f69e90a32e7d8f6f81075acfe6770d3ab8d780c3b0abc47e1a6` |
| `vishay_4n25.txt` | 4N25/4N26/4N27/4N28 | Vishay Semiconductors | doc 83725, rev. 1.8, 07-Jan-10 | `https://www.vishay.com/doc?83725` | 1, 2 | `27002435c523e03676cd50dea6779cd574a4a11fbb0cb5723d34a00d8c127052` |

## Which table each number was hand-read from

The assertions in `tests/test_isolation_ratings.py` were read off these
tables by eye before the parser was written. Table names are the vendor's.

### ISO7741 — §5.6 "Insulation Specifications" (page 9)

Two value columns, `DW-16` and `DBQ-16`. **DTI is printed in μm, not mm**
(`>17 μm` ⇒ 0.017 mm) — the one unit trap in this dialect.

| row | DW-16 | DBQ-16 |
|---|---|---|
| CLR, external clearance | >8 mm | >3.7 mm |
| CPG, external creepage | >8 mm | >3.7 mm |
| DTI, distance through the insulation | >17 μm | >17 μm |
| CTI, comparative tracking index | >600 V | >600 V |
| material group | I | I |
| VIORM, max repetitive peak isolation voltage | 2121 VPK (ISO774x) / 1414 VPK (ISO7741B) | 566 VPK |
| VIOTM, max transient isolation voltage | 8000 VPK | 4242 VPK |
| VIMP, max impulse voltage | 8000 VPK (ISO774x) / 6000 VPK (ISO7741B) | 5000 VPK |
| VIOSM, max surge isolation voltage | 12800 VPK (ISO774x) / 7800 VPK (ISO7741B) | 10000 VPK |
| pollution degree | 2 | 2 |
| VISO, max withstanding isolation voltage (UL 1577, page 10) | 5000 VRMS | 3000 VRMS |

Where a row prints one value per device variant, the extractor reports the
**lowest** — a part is never credited with a rating some orderable variant
of it does not have — and lists the spread in `warnings`.

### ISO1541 — §6.6 "Insulation Specifications" (page 8)

Single value column. **DTI is printed in mm here** (`0.014`), the same
parameter as ISO7741's `>17 μm` in a different unit; both fixtures are kept
precisely so the unit handling is pinned from both sides.

CLR >4 mm · CPG >4 mm · DTI 0.014 mm · CTI >400 V · material group II ·
VIORM 566 VPK · VIOTM 4242 VPK · pollution degree 2 · VISO 2500 VRMS.

The partial-discharge (`qpd`) rows on this page state `Vpd(m) = 1.2 × VIORM
= 680 VPK` and `1.875 × VIORM = 1062 VPK`. Those are **test stimuli derived
from** the rating, not ratings; `_symbol_is_a_row_head` exists to reject
them, and `test_iso1541_partial_discharge_stimuli_are_not_ratings` pins it.

### VOM617A — "Safety and Insulation Ratings" (page 4)

Vishay prose dialect: no symbol column for the distances, values wrap.

Pollution degree 2 · CTI 175 · VISO 3750 VRMS (UL1577, t = 1 min) ·
VIOTM 6000 Vpeak · VIORM 565 Vpeak · creepage ≥5 mm · clearance ≥5 mm ·
DTI ("Insulation thickness") ≥0.4 mm. Material group is **not stated**.

### 4N25 — "Absolute Maximum Ratings", COUPLER block (page 2)

The oldest dialect and the sparsest. VISO 5000 VRMS · creepage ≥7 mm ·
clearance ≥7 mm · "Isolation thickness between emitter and detector"
≥0.4 mm (this is DTI) · CTI 175.

**Not stated on this datasheet:** VIORM, VIOTM, VIMP, VIOSM, material
group, pollution degree. Those come back in `unknown` as declared-unknown.
This part is in the corpus specifically as the negative case: it is a real,
orderable, safety-rated optocoupler that still cannot satisfy a working-
voltage filter, and the selector must say so rather than pass it through.

## Datasheets that could NOT be fetched

Vendor sites that serve a JavaScript shell to `curl` and never a PDF, tried
and abandoned rather than faked:

* Broadcom (`docs.broadcom.com/doc/AV02-0173EN`) — SPA, HTML only.
* onsemi (`onsemi.com/pdf/datasheet/fod817*-d.pdf`) — 4xx HTML stub.
* Skyworks / Silicon Labs `si86xx` — HTML.
* Toshiba `TLP291`, Everlight `EL817`, LiteOn `LTV-817` — HTML.
* Vishay's own `vishay.com/docs/<n>/<part>.pdf` path — HTML shell. The
  `vishay.com/doc?<n>` query form does serve the PDF, which is how both
  Vishay fixtures were obtained.

The issue suggested "a Vishay/Broadcom opto and a TI digital isolator". The
Broadcom opto was substituted with a **second Vishay opto** (4N25) covering
a genuinely different table dialect; no fixture was invented to stand in for
a datasheet that could not be downloaded.
