"""The one file that imports ``easyeda2kicad``, run as a program of its own (#600).

``easyeda2kicad`` is AGPL-3.0 and SilkRoute is Apache-2.0, so SilkRoute never imports it:
:mod:`.lcsc` starts this file with Python, writes one JSON request to its standard input
and reads one JSON answer from its standard output. Nothing else in SilkRoute may import
this file, and this file imports nothing of SilkRoute
(``tests/test_footprint_writer_600.py`` holds both).

Requests: ``{"do": "search", "keyword", "page", "page_size", "use_cache"}`` and
``{"do": "fetch", "lcsc_id", "out_dir", "use_cache"}``. ``said`` in an answer is what the
library logged as an error; it catches network errors itself and returns "nothing found".
"""
from __future__ import annotations

import contextlib
import json
import logging
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any


@contextlib.contextmanager
def _logged_errors() -> Iterator[list[str]]:
    said: list[str] = []

    class _Listen(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            said.append(record.getMessage())

    listen, root = _Listen(level=logging.ERROR), logging.getLogger()
    root.addHandler(listen)
    try:
        yield said
    finally:
        root.removeHandler(listen)


def _search(request: dict, api: Any) -> dict:
    with _logged_errors() as said:
        found = api.search_jlcpcb_components(
            keyword=request["keyword"], page=request["page"], page_size=request["page_size"])
    return {"found": found, "said": said}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _fetch(request: dict, api: Any) -> dict:
    """``failed`` names the step that raised; the files of the steps before it stay."""
    from easyeda2kicad import (  # type: ignore[import-not-found]
        EasyedaFootprintImporter,
        EasyedaSymbolImporter,
        ExporterFootprintKicad,
        ExporterSymbolKicad,
    )
    lcsc_id, out_dir = request["lcsc_id"], Path(request["out_dir"])
    step = "download"
    try:
        with _logged_errors() as said:
            cad = api.get_cad_data_of_component(lcsc_id)
        if not cad:
            return {"cad": None, "said": said}
        out: dict[str, Any] = {
            "said": said, "cad": {k: _text(cad.get(k)) for k in ("title", "description", "uuid")}}
        step = "symbol"
        symbol = EasyedaSymbolImporter(cad).get_symbol()
        ExporterSymbolKicad(symbol).save_to_lib(
            str(out_dir / f"{lcsc_id}.kicad_sym"), "kicad_mcp_lcsc", overwrite=True)
        step = "footprint"
        footprint = EasyedaFootprintImporter(cad).get_footprint()
        out["package"] = _text(getattr(getattr(footprint, "info", None), "name", None))
        ExporterFootprintKicad(footprint).export(
            str(out_dir / f"{lcsc_id}.pretty" / f"{lcsc_id}.kicad_mod"),
            str(out_dir / "3dmodels"))
    except Exception as exc:  # noqa: BLE001  the caller words it
        return {"failed": step, "error": str(exc)}
    return {**out, **_model(cad, lcsc_id, out_dir / "3dmodels", api)}


def _model(cad: dict, lcsc_id: str, model_dir: Path, api: Any) -> dict[str, str]:
    """The 3D model's files. The footprint's export writes only the *reference* to them.
    A part without one, or with a broken one, is still a part."""
    try:
        from easyeda2kicad.easyeda.easyeda_importer import (  # type: ignore[import-not-found]
            Easyeda3dModelImporter,
        )
        from easyeda2kicad.kicad.export_kicad_3d_model import (  # type: ignore[import-not-found]
            Exporter3dModelKicad,
        )
        model = Easyeda3dModelImporter(
            easyeda_cp_cad_data=cad, download_raw_3d_model=True, api=api).output
        exporter = Exporter3dModelKicad(model_3d=model)
        if exporter.output is None:
            return {"model_note": f"no 3D model available on EasyEDA for {lcsc_id}"}
        model_dir.mkdir(parents=True, exist_ok=True)
        exporter.export(output_dir=str(model_dir), overwrite=True)
        step_file = model_dir / f"{exporter.output.name}.step"
    except Exception as exc:  # noqa: BLE001
        return {"model_note": f"3D model fetch failed for {lcsc_id}: {exc}"}
    if step_file.is_file():
        return {"step": str(step_file)}
    return {"model_note": "3D model exported but no .step produced (WRL only?)"}


def answer(request: dict) -> dict:
    try:
        from easyeda2kicad import EasyedaApi  # type: ignore[import-not-found]
        api = EasyedaApi(use_cache=request["use_cache"])
        return {"search": _search, "fetch": _fetch}[request["do"]](request, api)
    except Exception as exc:  # noqa: BLE001  the caller words it
        return {"error": str(exc) or type(exc).__name__}


def main() -> None:
    out, sys.stdout = sys.stdout, sys.stderr      # the library prints
    json.dump(answer(json.load(sys.stdin)), out)


if __name__ == "__main__":
    main()
