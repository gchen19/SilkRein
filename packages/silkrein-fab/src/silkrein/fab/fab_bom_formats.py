"""What each vendor BOM's columns were checked against, and what was not (#470).

One entry per vendor variant. ``checked`` is ``True`` only when the required
columns were read on a page the vendor itself publishes and every one of them
is in the file we write; a search engine's summary of a page we could not open
does not count, and neither does another project's exporter. ``basis`` lists
each source with ``access``:

``"read"``     the page itself was opened on ``date``;
``"search"``   the page could not be opened; a web search on ``date`` quoted it;
``"third_party"``  another project's published code or notes, opened on ``date``.

``states`` is what that source says, in our words. No vendor template file was
opened for any variant and no file was uploaded to any vendor, so every
``not_checked`` says what that leaves open.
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
        "checked": False,
        "required_by_vendor": [],
        "basis": [],
        "not_checked": "no LCSC page on its BOM upload was opened; the columns are a convention",
    },
    "digikey": {
        "checked": False,
        "required_by_vendor": [],
        "basis": [
            {"url": "https://github.com/Digi-Key/KiCad-Push-to-DigiKey",
             "access": "read", "date": _READ_ON,
             "states": "DigiKey's own KiCad add-on: a myLists list needs a part number and a "
                       "quantity; Customer Reference is optional. It describes the add-on, "
                       "not the spreadsheet upload"},
            {"url": "https://www.digikey.com/en/blog/q-a-from-digi-keys-list-management-webinar",
             "access": "search", "date": _READ_ON,
             "states": "columns are mapped during a myLists upload; Customer Reference is a "
                       "field they can be mapped to"},
            {"url": "https://github.com/cornellev/digikey-bom-converter",
             "access": "third_party", "date": _READ_ON,
             "states": "a cart upload with the headers Digi-Key Part Number, Manufacturer Part "
                       "Number, Quantity, Reference Designator; the first row is skipped and "
                       "Reference Designator has to be mapped by hand"},
        ],
        "not_checked": "no digikey.com page could be opened and none was found that lists the "
                       "upload's columns, so the headers and the required set are unconfirmed; "
                       "check the mapping screen after the upload",
    },
    "mouser": {
        "checked": False,
        "required_by_vendor": [],
        "basis": [
            {"url": "https://www.mouser.com/create-bom/",
             "access": "search", "date": _READ_ON,
             "states": "one part number and one quantity per line; a Mouser Part Number or a "
                       "Manufacturer Part Number column must be mapped, either is enough; "
                       ".xls, .xlsx or .csv under 4 MB; a sample template is offered"},
        ],
        "not_checked": "mouser.com could not be opened: the headers come from no page we read, "
                       "and the quoted rules are a search result's text. An account can also "
                       "have a limit on the number of lines",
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
                             if b["access"] == "read")
        return f"required columns read at {pages}; not checked: {fmt['not_checked']}"
    return f"not checked against a page the vendor publishes: {fmt['not_checked']}"


def stamp(variant: str) -> dict:
    """The report keys that say how far the variant's format was checked."""
    fmt = FORMATS[variant]
    return {
        "format_checked": fmt["checked"], "format_note": note(variant),
        "format_basis": [dict(b) for b in fmt["basis"]],
    }
