"""What each vendor BOM's columns were checked against, and what was not (#470).

One entry per vendor variant. ``checked`` is ``True`` only when the required
columns were read on a page the vendor itself publishes and every one of them
is in the file we write; a search engine's summary of a page we could not open
does not count, and neither does another project's exporter. ``basis`` lists
each source with ``access``:

``"read"``     the page itself was opened on ``date``;
``"screen"``   a person uploaded a file we wrote and sent a picture of the screen;
``"search"``   the page could not be opened; a web search on ``date`` quoted it;
``"third_party"``  another project's published code or notes, opened on ``date``.

``states`` is what that source says, in our words. LCSC's is the only vendor
template file that was opened (it is not in this repository), and no file was
uploaded to any vendor but Mouser and DigiKey; ``not_checked`` says what that leaves open.
"""
from __future__ import annotations

_READ_ON = "2026-12-23"

FORMATS: dict[str, dict] = {
    "jlcpcb": {
        "checked": True,
        "required_by_vendor": [["Comment"], ["Designator"], ["Footprint"], ["LCSC Part #"]],
        "basis": [
            {"url": "https://jlcpcb.com/help/article/bill-of-materials-for-pcb-assembly",
             "access": "read", "date": _READ_ON, "page_updated": "2026-09-09",
             "states": "the BOM must contain Comment, Designator and Footprint; "
                       ".csv, .xls or .xlsx"},
            {"url": "https://jlcpcb.com/help/article/"
                    "how-to-generate-the-bom-and-centroid-file-from-kicad",
             "access": "read", "date": _READ_ON, "page_updated": "2026-11-10",
             "states": "at least Comment, Designator, Footprint and the JLCPCB / LCSC Part #; "
                       "a header 'LCSC Part #' needs no reformatting; a blank part number "
                       "is chosen by hand after the upload"},
        ],
        "not_checked": "the sample .xlsx those pages link to was not opened and no file "
                       "was uploaded",
    },
    "lcsc": {
        "checked": True,
        "required_by_vendor": [["Quantity"], ["Mfr Part Number"]],
        "basis": [
            {"url": "https://wmsc.lcsc.com/ftbom/pub/bom/file/download/template",
             "access": "read", "date": _READ_ON,
             "states": "the file behind 'BOM Template' on the BOM page: Quantity and "
                       "Manufacture Part Number, then Manufacturer, Description, LCSC Part "
                       "Number, Package and Customer Part Number, each marked optional"},
            {"url": "https://www.lcsc.com/bom", "access": "read", "date": _READ_ON,
             "states": "Quantity is necessary, with one of LCSC Part Number, Mfr.# or "
                       "Description; columns are mapped from the file's contents and shown "
                       "for review; .xls, .xlsx or .csv under 4 MB, up to 800 lines"},
        ],
        "not_checked": "no file was uploaded. Our headers are not the template's words "
                       "(Mfr Part Number for Manufacture Part Number, LCSC Part # for LCSC "
                       "Part Number), so look at the mapping preview after the upload",
    },
    "digikey": {
        "checked": True,
        "required_by_vendor": [["DigiKey Part Number", "Manufacturer Part Number"]],
        "basis": [
            {"url": "https://www.digikey.com/en/mylists", "access": "screen", "date": _READ_ON,
             "states": "uploads of a three-part file, not signed in: every column starts at "
                       "'Skip', also with the names of its list, and choices are not "
                       "remembered. A DigiKey or a manufacturer part number must be set; a "
                       "quantity need not be, and is then blank. With all six columns set and "
                       "row 2 as the first part, all three parts were found with their "
                       "quantities. Without Manufacturer Name and the rest, NE555DR had "
                       "'Multiple matches found'"},
            {"url": "https://www.digikey.com/mylists/dist/main.fc4c3e770d9eb330.js",
             "access": "read", "date": _READ_ON,
             "states": "the script of that page, read by a person's browser session: the server "
                       "picks the columns; Customer Reference is cut to 48 characters and "
                       "Reference Designator to 255; a line is looked up by DigiKey number, "
                       "then manufacturer number, then Customer Reference; a quantity has to "
                       "be plain digits; a list made without signing in takes 300 lines"},
            {"url": "https://forum.digikey.com/t/857",
             "access": "read", "date": _READ_ON, "page_updated": "2025-06-11",
             "states": "a DigiKey employee's guide to uploading a KiCad BOM: assign columns to "
                       "the Digi-Key part number, manufacturer part number, customer reference "
                       "and quantity. Its screenshot of the mapping screen is from 2017"},
            {"url": "https://github.com/Digi-Key/KiCad-Push-to-DigiKey",
             "access": "read", "date": _READ_ON,
             "states": "DigiKey's own KiCad add-on: a myLists list needs a part number and a "
                       "quantity; Customer Reference is optional"},
            {"url": "https://forum.digikey.com/t/61356",
             "access": "read", "date": _READ_ON, "page_updated": "2025-10-23",
             "states": "a DigiKey engineer on the cart: a file is .xls, .xlsx, .csv or .txt; "
                       "Customer Reference is printed on the sales papers and pick labels"},
            {"url": "https://forum.digikey.com/t/44838",
             "access": "read", "date": _READ_ON,
             "states": "a myLists list has a reference designator column, which is not "
                       "printed on the label; Customer Reference is, and an employee "
                       "believes it holds 48 characters"},
            {"url": "https://forum.digikey.com/t/35801",
             "access": "read", "date": _READ_ON,
             "states": "users report that myLists cuts a reference designator field at 255 "
                       "characters without a message; an employee passed it on (2024-04-24)"},
        ],
        "not_checked": "an upload while signed in, .xlsx files, a file over 300 lines, and which "
                       "headers the server would pick by itself. On the mapping screen choose "
                       "row 2 (row 1 has the column names) and set all six columns by hand to "
                       "the choice of the same name",
    },
    "mouser": {
        "checked": True,
        "required_by_vendor": [["Mouser Part Number", "Mfr Part Number"]],
        "basis": [
            {"url": "https://www.mouser.com/bomtool/", "access": "screen", "date": _READ_ON,
             "states": "the mapping screen after an upload of a three-part file: a Mouser or "
                       "a manufacturer part number must be selected. The choices are Mouser "
                       "Part Number, Mfr Part Number, Customer Part # (cut at 21 characters), "
                       "Mfr Name, Quantity 1 to 5, Description, Package Type and Pb Free. A "
                       "header of 'Quantity' or 'Manufacturer' was left unset; the ones "
                       "written now were selected"},
            {"url": "https://www.mouser.com/create-bom/",
             "access": "search", "date": _READ_ON,
             "states": "one part number and one quantity per line; .xls, .xlsx or .csv "
                       "under 4 MB"},
        ],
        "not_checked": "the steps after the mapping screen. There is no choice for reference "
                       "designators: leave that column unset. An account can also have a "
                       "limit on the number of lines",
    },
    "pcbway": {
        "checked": True,
        "required_by_vendor": [["Designator"], ["Quantity"], ["MPN"], ["Footprint"]],
        "basis": [
            {"url": "https://github.com/pcbway/PCBWay-Plug-in-for-Kicad",
             "access": "read", "date": _READ_ON, "page_updated": "2026-03-31",
             "states": "PCBWay's own KiCad plug-in. README, 'About Bom': Designator, Quantity, "
                       "MPN/Part Number and Package/Footprint are necessary, Manufacturer and "
                       "Description/value optional. The BOM it uploads has the headers "
                       "Designator, Quantity, Value, Footprint, Package, MPN and Mount_Type "
                       "(smt or tht)"},
            {"url": "https://www.pcbway.com/smt_ordering_guide.html",
             "access": "search", "date": _READ_ON,
             "states": "designators, quantity, package and part numbers; better to mark each "
                       "component PTH or SMD; no PDF"},
        ],
        "not_checked": "pcbway.com could not be opened: the BOM template offered on its order "
                       "page was not compared, and no file was uploaded",
    },
}


def note(variant: str) -> str:
    """One sentence for the report: what was checked, where and when, and what not."""
    fmt = FORMATS[variant]
    if fmt["checked"]:
        pages = " and ".join(f"{b['url']} ({b['date']})" for b in fmt["basis"]
                             if b["access"] in ("read", "screen"))
        return f"required columns read at {pages}; not checked: {fmt['not_checked']}"
    return f"not checked against a page the vendor publishes: {fmt['not_checked']}"


def stamp(variant: str) -> dict:
    """The report keys that say how far the variant's format was checked."""
    fmt = FORMATS[variant]
    return {
        "format_checked": fmt["checked"], "format_note": note(variant),
        "format_basis": [dict(b) for b in fmt["basis"]],
    }
