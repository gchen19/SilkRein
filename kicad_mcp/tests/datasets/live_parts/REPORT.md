# Live-part ground truth: report (issue #570)

24 order codes in 21 datasheets (plus the TPS61088-Q1 one for its drawing). Each `truth.json` was transcribed twice,
independently, from the PDF alone, then compared field by field and settled on
the page. The two readings agreed on every pad position and size, every pin
number, name and type, and every exposed pad; the differences were labels,
name formatting and one unprinted paste value, now null. Judgement calls are
listed in each file's `uncertain`. Coordinates are millimetres, top view, +Y
down. Pages are PDF page indexes. `comparison.json` normalises rotation and reports
mirroring separately.

A pin that only takes an external part (bootstrap, compensation, soft start) is typed
`passive`, whatever the datasheet's I/O column says, because the datasheets disagree with each
other on it: BOOT is P, O and I in this set. `datasheet_type` keeps the type
the datasheet's own label gives. `SS/TR` stays `input`: it may follow another supply (#743).

Two more kinds of pin follow a rule and not the I/O column, for the same reason (#794). The
switch node of a switching converter is `power_out`: the column says P, O, I/O and I in this set. Pins
for a charge pump capacitor, a current sense resistor, a loop filter or a trim resistor are
`passive`: CP1, CP2, VCP, ISENA and ISENB on DRV8825, PLL_FLTM, PLL_FLTP and OSC_RES on TAS5731M,
FSW and ILIM on TPS61088 (#805). FSW on TPS62130 is a logic select and PROG on MCP73831 also turns
the charger off, so both stay `input`.
The switch node of TPS61088, a boost converter, is `power_out` too, although the column says I
(#811, decided by the owner on 2027-01-01): the part's own two MOSFETs drive the net, as in a buck.
Since #1361 `electrical_type` gives every converter's switch pin that type, whatever label was read.

## A. TPS61088 (RHL0020A): is `vqfn_rhl0020a()` mirrored? Yes.

TI numbers the package **counter-clockwise from pin 1 in top view**. The
generator and its golden number it clockwise, so both are mirrored.

| pin | TI land pattern (top view, +Y down) | generator and golden |
|---|---|---|
| 1 | (-0.75, **-2.15**) top edge, left | (-0.75, **+2.05**) bottom edge, left |
| 2 | (**-1.65**, **-1.75**) left column, top | (-1.50, **+1.75**) left column, bottom |
| 9 | (-1.65, **+1.75**) left column, bottom | (-1.50, **-1.75**) left column, top |
| 10 | (-0.75, **+2.15**) | (-0.75, **-2.05**) |
| 11 | (+0.75, **+2.15**) | (+0.75, **-2.05**) |
| 12 | (+1.65, **+1.75**) | (+1.50, **-1.75**) |
| 19 | (+1.65, **-1.75**) | (+1.50, **+1.75**) |
| 20 | (+0.75, **-2.15**) | (+0.75, **+2.05**) |

Every pad has the opposite Y sign with the same X sign. That is a reflection:
no rotation of the part on the board corrects it. A soldered part would have
pins 1-20 landing on the wrong pads.

Evidence:

- TPS61088-Q1 datasheet SLVSE52A, PDF p.33, "Example board layout", drawing
  4219071/A: pin 1 top left, 2 to 9 down the left side, 10 and 11 along the
  bottom, 12 to 19 up the right side, 20 top right.
- Same PDF, p.4, pinout captioned "Top View": VCC (1) top left, EN (2) to
  VIN (9) down the left. The TPS61088 datasheet ZHCSDP8A, PDF p.3, prints the
  same figure and the same pin table.
- Same PDF, p.32, "Package outline": here pin 1 *is* bottom left and 9/10 are
  at the top, but this numbered view shows the terminals and thermal pad from
  below. The unnumbered top view above it marks the pin 1 index area at the
  **top left**. The generator's order equals this bottom view, which is
  the likely source of the error.

Further differences, against the printed land pattern:

| quantity | TI, p.33 | generator |
|---|---|---|
| side column spacing, centre to centre | 3.3 mm (x = ±1.65) | 3.0 mm (x = ±1.50) |
| top/bottom row spacing | 4.3 mm (y = ±2.15) | 4.1 mm (y = ±2.05) |
| thermal pad, solder mask opening | 2.05 x 3.05 mm plus four 0.2 mm fingers to the short edges | 1.9 x 3.05 mm, no fingers |
| lead pads | 0.6 x 0.24 mm | 0.6 x 0.24 mm (agrees) |

Second drawing, same answer: the TPS61088 datasheet itself (ZHCSDP8A, 2015)
prints TI's older RHL drawings. PDF p.29, captioned "Bottom View", numbers
clockwise, so the top view is counter-clockwise; p.30 is the matching land
pattern, 4207830-3/H (pads 0.28 x 0.85 mm, outer extents 5.3 x 4.3 mm).

Independent CAD: KiCad's `Texas_VQFN-RHL-20` matches p.33 exactly, and LCSC
C87357 is within 0.08 mm of it (it follows the older drawing). Neither is
mirrored. The repo golden fits only after a reflection.

The TPS61088 datasheet no longer resolves on ti.com (HTTP 404 on the datasheet
links and the product page, 2026-12-21). The copy used is TI's own document as
hosted by LCSC; RHL0020A comes from TI's TPS61088-Q1 datasheet, which uses the
same RHL package.

## B. Two-lead DPAK: which numbers do the leads and tab carry?

Part: NTD20P06LT4G (active). NTD5867NL was tried first and is discontinued.

| source | left lead | cut centre lead | right lead | tab |
|---|---|---|---|---|
| onsemi datasheet, p.1 and p.7 (CASE 369C, STYLE 2) | 1 gate | 2 drain, no land | 3 source | **4** drain |
| LCSC C179611, footprint and symbol | 1 | none | 3 | **2** |
| KiCad `TO-252-2` | 1 | none | 3 | **2** |
| KiCad `TO-252-3_TabPin4` | 1 | 2, has a land | 3 | **4** |

A symbol made from this datasheet has pins 1 to 4, while the usual two-lead
footprints have pads 1, 2 and 3. Pin 4 then has no pad unless 2 and 4 are
treated as one drain terminal. No KiCad stock footprint has pads 1, 3 and 4 only.

## Results

LCSC = EasyEDA CAD through easyeda2kicad 1.0.1. "Untyped" pins are typed `unspecified`.

| part | LCSC | LCSC footprint | LCSC symbol pin types | KiCad stock footprint | KiCad stock symbol |
|---|---|---|---|---|---|
| TPS54331DR | C9865 | ok | 5 of 8 untyped; PH typed power_in | ok | none |
| TPS54331DDAR | C90761 | ok | 5 of 9 untyped; PH typed power_in | ok | none |
| LMR33630ADDAR | C841384 | ok | 9 of 9 untyped | ok | ok |
| TPS563201DDCR | C116592 | ok | 6 of 6 untyped | ok | ok |
| TPS62130RGTR | C43590 | ok | 7 of 17 untyped; SW typed power_in | ok | ok |
| TPS61088RHLR | C87357 | ok | 21 of 21 untyped | ok | none |
| TPS546D24ARVFR | C507280 | ok | 41 of 41 untyped | none | none |
| TPS7A4700RGWR | C114839 | ok | 21 of 21 untyped | ok | TPS7A4701; NC pins left out |
| MCP73831T-2ACI-OT | C424093 | ok | 5 of 5 untyped | ok | ok |
| MCP73831T-2ACI-MC | C411870 | ok | 9 of 9 untyped | ok | no EP pin |
| MMBT3904 | C81464 | wrong SOT-23 variant (too large) | COLLECTOR, EMITTER typed input | ok | ok |
| AO3400A | C20917 | wrong SOT-23 variant (too small) | 3 of 3 untyped | ok | ok |
| NTD20P06LT4G | C179611 | tab is 2, datasheet 4 | 3 of 3 untyped | tab is 2, datasheet 4 | none |
| LM358DR | C5423 | ok | ok | ok | ok |
| LM358P | C5213 | ok | 8 of 8 untyped | ok | ok |
| LM393DR | C67470 | ok | 8 of 8 untyped | ok | ok |
| NE555DR | C7593 | ok | 8 of 8 untyped | ok | DISCH typed input |
| SN74HC595PWR | C273642 | ok | 16 of 16 untyped | ok | ok |
| TPS3839G33DBZR | C485802 | ok | 3 of 3 untyped | ok | ok |
| TLV803SDBZR | C132016 | ok | 3 of 3 untyped | ok | none |
| STM32F407VET6 | C28730 | ok | 1 of 100 untyped; VCAP_1, VCAP_2 typed power_in | ok | NRST typed input |
| TAS5731MPHPR | C181751 | ok | 48 of 49 untyped | ok (other exposed pad revision) | none |
| DRV8825PWPR | C81582 | ok | 28 of 29 untyped | ok | none |
| ESP32-S3-WROOM-1 | C2913202 | ok | 41 of 41 untyped | ok | ok |

## C. Pages holding the ordered package

"Window" is the first 5 plus the last 12 pages, as described in the request.

| part | outline | land pattern | pin table | pages | outside the window |
|---|---|---|---|---|---|
| TPS54331DR | 38 | 39 | 3 | 41 | none |
| TPS54331DDAR | 35-36 | 37 | 3 | 41 | none |
| LMR33630ADDAR | 57 | 58 | 5 | 60 | none |
| TPS563201DDCR | 25 | 26 | 3 | 30 | none |
| TPS62130RGTR | 40 | 41 | 3 | 43 | none |
| TPS61088RHLR, own PDF (older drawing) | 28-29 | 30 | 3 | 31 | none |
| TPS61088-Q1 PDF (RHL0020A) | 32 | 33 | 4 | 35 | none |
| TPS546D24ARVFR | 176 | 177 | 3-5 | 179 | none |
| TPS7A4700RGWR | 29 | 30 | 3-4 | 32 | none |
| MCP73831T-2ACI-OT | 22-23 | 24 | 11 | 29 | pin table |
| MCP73831T-2ACI-MC | 20 | 21 | 11 | 29 | pin table |
| MMBT3904 | 9 | 9 | 10 | 11 | none |
| AO3400A | - | - | 1 | 5 | none |
| NTD20P06LT4G | 7 | 7 | 1 | 9 | none |
| LM358DR | 59 | 60 | 3 | 68 | none |
| LM358P | 64 | - | 3 | 68 | none |
| LM393DR | 43 | 44 | 3 | 56 | outline, land pattern |
| NE555DR | 28 | 29 | 3 | 39 | none |
| SN74HC595PWR | 37 | 38 | 3 | 41 | none |
| TPS3839G33DBZR | 28 | 29 | 5 | 35 | none |
| TLV803SDBZR | 22 | 23 | 4 | 25 | none |
| STM32F407VET6 | 172-174 | 174 | 49-61 | 206 | outline, land pattern, pin table |
| TAS5731MPHPR | 79-82 | 83 | 4-6 | 84 | pin table |
| DRV8825PWPR | 33 | 34 | 3-4 | 36 | none |
| ESP32-S3-WROOM-1 | 42 | 45 | 11-12 | 53 | pin table |

The window loses real data on two kinds of datasheet:

- **STM32F407VET6**: the outline (172-174), the land pattern (174) and the whole
  LQFP100 pin table are all outside it.
- **LM393DR**: the D-package outline (43) and land pattern (44) are just before
  the last 12 pages (45-56); only the stencil (45) is inside.

Pin tables also fall outside for MCP73831 (11), TAS5731M (page 6 of 4-6) and
ESP32-S3-WROOM-1 (11-12). TPS54331's DDA pages 35 to 37 are images with no text
layer, so a text search for the package code finds only the D package.
Several datasheets print two drawings of the ordered package (LMR33630 54-59,
DRV8825 30-35, TAS5731M 79-82) without saying which one the order code uses.

## D. How often is LCSC wrong on this set?

- **Footprints: 21 of 24 agree with the datasheet** in numbering, orientation and
  package. None is mirrored and no signal pad is misnumbered. MMBT3904 and
  AO3400A are drawn for the wrong SOT-23 body, one too large and one too small.
  NTD20P06L numbers the tab 2 instead of 4. For LM358P only pitch, row spacing
  and numbering order could be checked, because TI prints no land pattern.
- **Pin types: 23 of 24 symbols have untyped or wrongly typed pins.** 299 of 428 pins are
  `unspecified`. Of the 129 that carry a type, 9 differ from the datasheet:
  the switch node typed `power_in` on TPS54331 (both packages) and TPS62130
  (3 pins), emitter and collector typed `input` on MMBT3904, and
  VCAP_1/VCAP_2 on the STM32F407, which is arguable. Only LM358DR is fully typed
  and right.
- **Pin names and numbers: correct on 23 of 24**, apart from formatting and EP
  naming. MMBT3904's pins are named 1, 2 and 3.
- **KiCad 10.0.9 stock**: no stock footprint is mirrored or misnumbered, apart
  from the DPAK tab. Symbol issues: NE555D types DISCH as `input` although it is
  an open-collector output, STM32F407VETx types NRST as `input` although it is
  I/O, and MCP73831-2-MC has no pin for the exposed pad, which must go to VSS.

## Order codes

- All TI and onsemi codes used are listed as active in their datasheets.
  NTD5867NL (tried first for the DPAK) is discontinued.
- STM32F407VET6 is "in full production" (p.1); the full code is not printed but
  follows from the ordering scheme (p.186).
- Microchip, AOS and Espressif datasheets print no lifecycle status.
- Chosen here: TPS3839G33DBZR (push-pull) and TLV803SDBZR (open-drain)
  supervisors, TAS5731MPHPR for the exposed-pad HTQFP, NTD20P06LT4G for the DPAK.

## Not obtained

- TPS61088 from ti.com: HTTP 404 on the datasheet links and the product page.
  A TI copy hosted by LCSC was used, plus the -Q1 datasheet for RHL0020A. The
  current revision, which a search result gives as SLVSCM8D, was not seen.
- AO3400A pin numbers: AOS prints only the letters G, S and D. 1/2/3 is the
  usual convention. The package drawing is a separate AOS document.
- LM358P land pattern and hole size: not printed.
- ESP32-S3-WROOM-1 clearance around the antenna: the datasheet marks the
  18 x 6 mm antenna area and refers to Espressif's Hardware Design Guidelines
  for the rest; that document was not read. Thermal via diameter is not printed.
- Exposed pad solder mask openings are not printed for several parts; they are
  null in `truth.json`.
- Ultra Librarian: no bundles were available, so it was not compared.

## Sources

Retrieved 2026-12-21. KiCad library 10.0.9.

| parts | document | pages | SHA-256 | URL |
|---|---|---|---|---|
| TPS54331DR, TPS54331DDAR | SLVS839H, Oct 2023 | 41 | f038dc3e6d1e6ab348fc1fe478f76510a7704f32f73bc6260b7713fbf46a0346 | https://www.ti.com/lit/ds/symlink/tps54331.pdf |
| LMR33630ADDAR | SNVSAN3F, F (November 2020) | 60 | 3b0920a4e56a0b3f5f214a6317d3c06cff6e541e5054024adc31c30acc50c04a | https://www.ti.com/lit/ds/symlink/lmr33630.pdf |
| TPS563201DDCR | SLVSD90B, B (September 2024) | 30 | 43e226901018e9008470c5bb74d00aa34ce298c05fc186a8aec53a6c05573964 | https://www.ti.com/lit/ds/symlink/tps563201.pdf |
| TPS62130RGTR | SLVSAG7F, Nov 2021 | 43 | f9b1af285622c0cf1a5991f9641a6e64c5e6d899e52cc0b1632808742019579f | https://www.ti.com/lit/ds/symlink/tps62130.pdf |
| TPS61088RHLR | ZHCSDP8A, May 2015 | 31 | fd51e71c2b1284d7c7c3ee0d27a31c8e95f18297980f0071cdc4d9c5d826fc35 | https://datasheet.lcsc.com/datasheet/pdf/7466a2af04454f0896e70eb827692387.pdf?productCode=C87357 |
| TPS61088RHLR (RHL0020A) | SLVSE52A, Nov 2018 | 35 | bc73acc0edc8bf7f34befadd101c748f2cb2689437356443cea1b1f66187890e | https://www.ti.com/lit/ds/symlink/tps61088-q1.pdf |
| TPS546D24ARVFR | SLUSDN0A, A (November 2020) | 179 | 3e3386f3a58051d99d7d0c97ca63c95b8154f92a144bd7e07e0467794f291c2e | https://www.ti.com/lit/ds/symlink/tps546d24a.pdf |
| TPS7A4700RGWR | SBVS204G, G (May 2026) | 32 | 8ca46a9968923d2ec9a4deedacfe37220ee5159f4570009cb7c3163661c5dfe0 | https://www.ti.com/lit/ds/symlink/tps7a47.pdf |
| MCP73831T-2ACI/OT, /MC | DS20001984H, Revision H (June 2020) | 29 | 75297f2a5235599368381adfb63df2652cc22d757f171f388147b2ab3d32776f | https://ww1.microchip.com/downloads/en/DeviceDoc/MCP73831-Family-Data-Sheet-DS20001984H.pdf |
| MMBT3904 | Rev. 15, Sep 2026 | 11 | 36841c3e4613facaeda229a7a2e4a9dfdb01e7d3440c2a19422a2c7d582fbecd | https://www.onsemi.com/pdf/datasheet/mmbt3904lt1-d.pdf |
| AO3400A | Rev 3.1, July 2023 | 5 | 9c60d0b6c1ddc7609a4b788a91181468d8ffe6c3e9ba425c3d8ffc5ba88c5033 | https://www.aosmd.com/pdfs/datasheet/AO3400A.pdf |
| AO3400A (package) | PO-00001 version N | 1 | b6fac64d55f133ce74dd85ddddc618c3d5408e9531cb21e660f6a8ef3d8c5408 | https://www.aosmd.com/sites/default/files/res/package/SOT23.pdf |
| NTD20P06LT4G | Rev. 9, Feb 2026 | 9 | 00e399cc12256e936e86704e7b46f1bbebb5afbb8ef762ff3992f3241c020a11 | https://www.onsemi.com/pdf/datasheet/ntd20p06l-d.pdf |
| LM358DR, LM358P | SLOS068AB, Rev. AB (revised October 2024) | 68 | 35a32f4218f302b7b0005085644b7ff2678b1230a46cd367a2c10cf7992f3627 | https://www.ti.com/lit/ds/symlink/lm358.pdf |
| LM393DR | SLCS005AH, Rev. AH (revised April 2025) | 56 | 8d2053d8de92f1e87b74dd27cb561f11f3a15b1ac32d8be17921f6858f8b0213 | https://www.ti.com/lit/ds/symlink/lm393.pdf |
| NE555DR | SLFS022K, Rev. K (revised March 2026) | 39 | 888b3cd9613bbd6335a1d436c68cfead52bcf6337b31f5ae9f517d3e8ccab54c | https://www.ti.com/lit/ds/symlink/ne555.pdf |
| SN74HC595PWR | SCLS041J, Rev. J (revised October 2021) | 41 | a0eaf2e1e5ee5930c00dbd12ddd39072af529b4a62c539c470520ff3c9b4a71c | https://www.ti.com/lit/ds/symlink/sn74hc595.pdf |
| TPS3839G33DBZR | SBVS193D, Rev. D (revised July 2015) | 35 | a18940237afc63cf6d1a0bb5e1c8c0b2c3274e01c47fa5f27e470a005072621b | https://www.ti.com/lit/ds/symlink/tps3839.pdf |
| TLV803SDBZR | SBVS157E, Rev. E (revised December 2020) | 25 | 06903c775157dc9d5ce422a18b84bb003c76e20f6f0ec66084f0841f298acf89 | https://www.ti.com/lit/ds/symlink/tlv803.pdf |
| STM32F407VET6 | DS8626, Rev 12 | 206 | 1f41b4fa49a9960215ebb76cd0a75f20241db82eed60d308345a80463caeed22 | https://www.st.com/resource/en/datasheet/stm32f407ve.pdf |
| TAS5731MPHPR | SLOS838C, C (July 2013, revised August 2015); package addendum dated 6-Feb-2026 | 84 | e98009e35a580616570f63ea94935ffdae016a2289856896946de445dab092ae | https://www.ti.com/lit/ds/symlink/tas5731m.pdf |
| DRV8825PWPR | SLVSA73F, F (July 2014) | 36 | 89082db6394fb0bc8115bfc7f2842c6cea83b2cd92fa297cfcefbda5da8d4179 | https://www.ti.com/lit/ds/symlink/drv8825.pdf |
| ESP32-S3-WROOM-1 | v1.8 (2026-03-02) | 53 | 27d71971da07c280c6068d08c74720d1a25b8f20cf8494dc1765bdd28d40d435 | https://www.espressif.com/sites/default/files/documentation/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf |
