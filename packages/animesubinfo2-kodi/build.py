"""Build the add-on's installable ZIP, with every dependency inside.

Run it with `uv run packages/animesubinfo2-kodi/build.py`; the ZIP goes to dist.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

PACKAGE = Path(__file__).resolve().parent
WORKSPACE = PACKAGE.parents[1]
ADDON_ID = "service.subtitles.animesubinfo"
#: Python of the oldest supported Kodi; decides which backports are bundled.
KODI_PYTHON = "3.11"


def uv(*arguments: str | Path) -> str:
    command = ["uv", *map(str, arguments)]
    return subprocess.run(
        command, cwd=WORKSPACE, check=True, stdout=subprocess.PIPE, text=True
    ).stdout


def install_packages(target: Path, scratch: Path) -> None:
    """Install the add-on's code and its locked dependencies into `target`."""
    requirements = scratch / "requirements.txt"
    uv(
        *("export", "--quiet", "--locked", "--package", PACKAGE.name, "--no-default-groups"),
        # Native code; the bundled anitopy does its job.
        *("--prune", "anitomy-ng"),
        *("--no-emit-workspace", "--output-file", requirements),
    )
    wheels = scratch / "wheels"
    for package in ("animesubinfo2", PACKAGE.name):
        uv("build", "--quiet", "--wheel", "--package", package, "--out-dir", wheels)

    install = (
        *("pip", "install", "--quiet", "--target", target, "--no-deps"),
        *("--python-version", KODI_PYTHON),
    )
    uv(*install, "--require-hashes", "--requirement", requirements)
    uv(*install, *sorted(wheels.glob("*.whl")))

    shutil.rmtree(target / "bin", ignore_errors=True)
    (target / ".lock").unlink(missing_ok=True)
    # The installer's bookkeeping, with paths and times of this very build.
    for note in ("RECORD", "direct_url.json", "uv_cache.json", "uv_build.json"):
        for path in target.glob(f"*.dist-info/{note}"):
            path.unlink()
    native = [path.name for path in target.rglob("*") if path.suffix in {".so", ".pyd", ".dylib"}]
    if native:
        raise SystemExit(f"Not usable on every platform: {', '.join(native)}")


def write_zip(source: Path, archive: Path) -> None:
    """Pack a directory under its own name; equal content gives equal bytes."""
    with ZipFile(archive, "w") as bundle:
        for path in sorted(source.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                info = ZipInfo(path.relative_to(source.parent).as_posix())
                info.external_attr = 0o644 << 16
                bundle.writestr(info, path.read_bytes(), ZIP_DEFLATED)


def build(output: Path) -> Path:
    version = uv("version", "--package", PACKAGE.name, "--short").strip()
    output.mkdir(parents=True, exist_ok=True)
    archive = output / f"{ADDON_ID}-{version}.zip"
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        addon = scratch / ADDON_ID
        shutil.copytree(PACKAGE / "addon", addon)
        shutil.copy(PACKAGE / "LICENSE", addon / "LICENSE.txt")
        install_packages(addon / "resources" / "lib", scratch)
        manifest = ElementTree.parse(addon / "addon.xml")
        manifest.getroot().set("version", version)
        manifest.write(addon / "addon.xml", encoding="UTF-8", xml_declaration=True)
        write_zip(addon, archive)
    return archive


if __name__ == "__main__":
    print(build(WORKSPACE / "dist"))
