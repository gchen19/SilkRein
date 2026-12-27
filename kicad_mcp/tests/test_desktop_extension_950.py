"""The desktop extension, the registry entry and what an install needs for them (#950)."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from silkrein.core import pdf_png
from silkrein.server import instructions, tool_profiles

from tests.util.product_tree import REPO

MAP = json.loads((REPO / "evals/tool_groups.json").read_text(encoding="utf-8"))
MANIFEST = json.loads((REPO / "mcpb/manifest.json").read_text(encoding="utf-8"))
SERVER = json.loads((REPO / "server.json").read_text(encoding="utf-8"))


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(f"_{path.stem}_950", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def build():
    return _load(REPO / ".github/build_mcpb.py")


@pytest.fixture(scope="module")
def start():
    return _load(REPO / "mcpb/src/server.py")


# --- one release, one set of numbers ------------------------------------------
def test_every_file_names_the_release(build):
    assert build.problems() == []


@pytest.mark.parametrize(("file", "old", "where"), [
    ("mcpb/manifest.json", '"version": "', "mcpb/manifest.json"),
    ("mcpb/pyproject.toml", "]==", "the silkrein pin"),
    ("server.json", '"version": "', "server.json"),
    ("packages/silkrein/README.md", "mcp-name: ", "mcp-name"),
])
def test_another_number_in_any_of_them_is_refused(build, tmp_path, file, old, where):
    for name in ("mcpb/manifest.json", "mcpb/pyproject.toml", "server.json",
                 "packages/silkrein/README.md", "packages/silkrein/pyproject.toml"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, tmp_path / name)
    assert build.problems(tmp_path) == []
    text = (tmp_path / file).read_text(encoding="utf-8")
    assert old in text
    (tmp_path / file).write_text(text.replace(old, old + "9"), encoding="utf-8")
    assert any(where in p for p in build.problems(tmp_path))


def test_the_bundle_is_the_same_every_time_and_holds_only_its_files(build, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one, two = build.pack(tmp_path / "a"), build.pack(tmp_path / "b")
    assert one.read_bytes() == two.read_bytes()
    with zipfile.ZipFile(one) as z:
        assert sorted(z.namelist()) == ["icon.png", "manifest.json", "pyproject.toml",
                                        "src/server.py"]


def test_the_registry_entry_points_at_the_bundle(build, tmp_path):
    bundle = build.pack(tmp_path)
    pypi, mcpb = build.registry_entry(bundle)["packages"]
    assert pypi["registryType"] == "pypi"
    version = build.release_version()
    assert mcpb["identifier"].endswith(f"/v{version}/silkrein-{version}.mcpb")
    assert re.fullmatch(r"[0-9a-f]{64}", mcpb["fileSha256"])
    assert len(SERVER["packages"]) == 1, "the bundle's entry is added by the build"
    assert len(SERVER["description"]) <= 100, "the registry's limit"


# --- the dialog and the start script agree -------------------------------------
def test_the_switches_are_the_profiles_and_have_one_default(start):
    config = MANIFEST["user_config"]
    switches = {k.removeprefix("tools_"): v["default"] for k, v in config.items()
                if k.startswith("tools_")}
    assert switches == start.TOOL_SETS
    assert set(switches) == set(MAP["profiles"])


def test_every_setting_reaches_the_server_and_every_placeholder_is_a_setting():
    env = MANIFEST["server"]["mcp_config"]["env"]
    named = {m for v in env.values() for m in re.findall(r"\$\{user_config\.(\w+)\}", v)}
    assert named == set(MANIFEST["user_config"])


def test_keys_are_marked_secret_in_both():
    for name, setting in MANIFEST["user_config"].items():
        assert bool(setting.get("sensitive")) == name.startswith(("digikey", "mouser")), name
    for var in SERVER["packages"][0]["environmentVariables"]:
        assert var["isSecret"] == var["name"].startswith(("DIGIKEY", "MOUSER")), var["name"]


@pytest.mark.parametrize(("said", "want"), [
    ({}, "design,review"),
    ({"DESIGN": "true", "REVIEW": "false", "FAB": "true"}, "design,fab"),
    ({"DESIGN": "false", "REVIEW": "false"}, "design"),     # nothing on is not everything
])
def test_the_switches_become_one_profile(start, said, want):
    env = {start.SWITCH + k: v for k, v in said.items()}
    assert start.choose_tools(env) == want
    assert env == {start.PROFILE: want}
    assert tool_profiles.tools_of(tuple(want.split(",")), MAP)[1]


def test_a_setting_left_empty_is_no_setting(start):
    env = {"KICAD_BIN": "${user_config.kicad_cli}", "MOUSER_API_KEY": "",
           "DIGIKEY_CLIENT_ID": "abc", "OTHER": ""}
    gone = start.drop_unset(env, ["KICAD_BIN", "MOUSER_API_KEY", "DIGIKEY_CLIENT_ID"])
    assert gone == ["KICAD_BIN", "MOUSER_API_KEY"]
    assert env == {"DIGIKEY_CLIENT_ID": "abc", "OTHER": ""}


def test_program_folders_go_behind_the_path(start, tmp_path):
    env = {"PATH": "/usr/bin"}
    start.add_program_dirs(env, (str(tmp_path), str(tmp_path / "none"), "/usr/bin"))
    assert env["PATH"].split(start.os.pathsep) == ["/usr/bin", str(tmp_path)]


def test_it_leaves_its_own_folder_and_the_root_but_not_a_project(start, tmp_path, monkeypatch):
    home, own, project = tmp_path / "home", tmp_path / "extension", tmp_path / "project"
    for folder in (home, own / "src", project):
        folder.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    for begin, end in ((own, home), (own / "src", home), (Path(tmp_path.anchor), home),
                       (project, project)):
        monkeypatch.chdir(begin)
        start.leave_own_folder(own.resolve())
        assert Path.cwd() == end.resolve(), begin


def test_its_own_folder_is_the_one_uv_starts_it_in(start):
    """``uv run --directory ${__dirname}``: the folder with ``pyproject.toml``."""
    args = MANIFEST["server"]["mcp_config"]["args"]
    assert args[args.index("--directory") + 1] == "${__dirname}"
    assert start.leave_own_folder.__defaults__ == ((REPO / "mcpb").resolve(),)


# --- the profiles without a checkout --------------------------------------------
def test_an_install_reads_its_own_copy_of_the_map(monkeypatch):
    assert tool_profiles.find_map({}) == tool_profiles.CHECKOUT_MAP
    monkeypatch.setattr(tool_profiles, "CHECKOUT_MAP", Path("/nonexistent/map.json"))
    assert tool_profiles.find_map({}) == tool_profiles.PACKAGED_MAP
    assert json.loads(tool_profiles.PACKAGED_MAP.read_text(encoding="utf-8")) == MAP


def test_design_has_every_tool_the_instructions_name():
    text = "\n".join(line for _, lines in instructions.SECTIONS for line in lines)
    named = instructions.tools_named(text)
    assert len(named) > 20
    assert named - tool_profiles.tools_of(("design",), MAP)[1] == set()


@pytest.mark.parametrize("profile", MAP["profiles"])
def test_a_profile_that_patches_a_route_can_make_the_record_it_needs(profile):
    """``patch_route`` refuses a board without the record of ``route_with_intent``."""
    served = tool_profiles.tools_of((profile,), MAP)[1]
    assert "patch_route" not in served or "route_with_intent" in served


# --- pictures without poppler ----------------------------------------------------
def _pdf(path: Path, pages: int) -> Path:
    """Blank A5 pages; page 2 has a black square of 72 pt in its lower left corner."""
    pdfium = pytest.importorskip("pypdfium2")
    doc = pdfium.PdfDocument.new()
    for n in range(pages):
        page = doc.new_page(420, 595)
        if n == 1:
            square = pdfium.raw.FPDFPageObj_CreateNewRect(0, 0, 72, 72)
            pdfium.raw.FPDFPageObj_SetFillColor(square, 0, 0, 0, 255)
            pdfium.raw.FPDFPath_SetDrawMode(square, pdfium.raw.FPDF_FILLMODE_WINDING, False)
            pdfium.raw.FPDFPage_InsertObject(page, square)
            page.gen_content()
    doc.save(path)
    return path


def test_the_stand_in_writes_what_pdftoppm_would(tmp_path):
    image = pytest.importorskip("PIL.Image")
    pdf = _pdf(tmp_path / "in.pdf", 2)
    assert pdf_png.main(["-r", "144", "-png", str(pdf), str(tmp_path / "page")]) == 0
    assert sorted(p.name for p in tmp_path.glob("*.png")) == ["page-1.png", "page-2.png"]
    with image.open(tmp_path / "page-2.png") as im:
        assert im.size == (840, 1190)
        assert im.getpixel((10, 1180)) == (0, 0, 0)
        assert im.getpixel((10, 10)) == (255, 255, 255)
        assert im.getpixel((160, 1180)) == (255, 255, 255)


def test_the_stand_in_imports_nothing_from_the_folder_it_is_started_in(tmp_path, monkeypatch):
    """That folder can be somebody else's board."""
    pdf = _pdf(tmp_path / "in.pdf", 1)
    for name in ("numpy", "argparse", "pypdfium2", "silkrein"):
        (tmp_path / f"{name}.py").write_text(f"open('ran-{name}', 'w')\n", encoding="utf-8")
    monkeypatch.setattr(pdf_png.shutil, "which", lambda name: None)
    done = subprocess.run([*pdf_png.command(), "-r", "72", "-png", str(pdf), "page"],
                          cwd=tmp_path, capture_output=True, text=True, check=False, timeout=60)
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "page-1.png").exists()
    assert list(tmp_path.glob("ran-*")) == []


def test_poppler_comes_first_and_pdfium_second(monkeypatch):
    monkeypatch.setattr(pdf_png.shutil, "which", lambda name: f"/opt/{name}")
    assert pdf_png.command() == ["/opt/pdftoppm"]
    assert pdf_png.engine(pdf_png.command()) == "pdftoppm"
    monkeypatch.setattr(pdf_png.shutil, "which", lambda name: None)
    assert pdf_png.command() == [sys.executable, "-P", pdf_png.__file__]
    assert pdf_png.engine(pdf_png.command()) == "pypdfium2"
    monkeypatch.setattr(pdf_png.importlib.util, "find_spec", lambda name: None)
    assert pdf_png.command() is None
