"""Build the downloadable application for the computer this runs on.

    python packaging/build_app.py <output folder> [<conda environment with Tesseract>]

macOS: ShodhKosha.app in a .dmg. Windows: a .zip with ShodhKosha.exe. Use an
output folder outside OneDrive; the build writes thousands of files.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bundle_ocr  # noqa: E402
import make_icon  # noqa: E402

# Parts loaded by name or with data files, which PyInstaller cannot see by itself.
_COLLECT_ALL = ("pymupdf", "pymupdf4llm", "certifi")


def check(output: Path) -> None:
    """Let the packaged program convert a small PDF, which needs most of its parts."""
    import json

    import pymupdf

    if sys.platform == "darwin":
        program = output / "dist" / "ShodhKosha.app" / "Contents" / "MacOS" / "ShodhKosha"
    else:
        program = output / "dist" / "ShodhKosha" / "ShodhKosha.exe"
    pdf_path, result_path = output / "check.pdf", output / "check.json"
    result_path.unlink(missing_ok=True)
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Packaging check", fontsize=22)
    page.insert_text((72, 120), "Some body text, so that the heading is not taken for a page header.")
    document.save(pdf_path)
    document.close()
    subprocess.run(
        [str(program), "--convert-to-markdown", str(pdf_path), str(result_path)],
        check=True, timeout=180,
    )
    if "Packaging check" not in json.loads(result_path.read_text(encoding="utf-8"))["pages"][0]:
        raise RuntimeError("The packaged program did not convert the test PDF.")


def add_ocr(output: Path, environment: Path) -> None:
    """Put Tesseract inside the application and let it read a small picture."""
    import os

    import pymupdf

    if sys.platform == "darwin":
        application = output / "dist" / "ShodhKosha.app"
        target = application / "Contents" / "Resources" / "ocr"
    else:
        target = output / "dist" / "ShodhKosha" / "ocr"
    program = bundle_ocr.bundle(environment, target)
    if sys.platform == "darwin":  # the contents changed, so seal the application again
        subprocess.run(["codesign", "--force", "--sign", "-", str(application)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(application)], check=True)
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Scanned nanorods", fontsize=24)
    picture = output / "scan.png"
    document[0].get_pixmap(dpi=200).save(picture)
    # Nothing from this computer's own programs may be needed.
    minimal = {name: os.environ[name] for name in ("SYSTEMROOT", "TEMP", "TMP") if name in os.environ}
    read = subprocess.run(
        [str(program), str(picture), "stdout", "-l", "eng", "--tessdata-dir", str(target / "tessdata")],
        check=True, capture_output=True, text=True, env=minimal, timeout=120,
    ).stdout
    if "Scanned nanorods" not in read:
        raise RuntimeError(f"The packaged Tesseract did not read the picture: {read!r}")


def build(output: Path, ocr_environment: Optional[Path] = None) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    icon = make_icon.main(output / "icon")
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--name", "ShodhKosha",
        "--icon", str(icon), "--distpath", str(output / "dist"), "--workpath", str(output / "build"),
        "--specpath", str(output), "--paths", str(ROOT),
        "--osx-bundle-identifier", "io.github.magnanijeevesh.shodhkosha",
    ]
    for package in _COLLECT_ALL:
        command += ["--collect-all", package]
    subprocess.run([*command, str(ROOT / "run_shodhkosha.py")], check=True)
    check(output)
    if ocr_environment is not None:
        add_ocr(output, ocr_environment)

    # install.sh and install.ps1 download these files by name.
    machine = {"arm64": "Apple-Silicon", "x86_64": "Intel"}.get(platform.machine(), "x64")
    if sys.platform == "darwin":
        image_root = output / "image"
        shutil.rmtree(image_root, ignore_errors=True)
        image_root.mkdir()
        application = output / "dist" / "ShodhKosha.app"
        subprocess.run(["ditto", str(application), str(image_root / application.name)], check=True)
        (image_root / "Applications").symlink_to("/Applications")
        shutil.copy2(ROOT / "LICENSE", image_root / "LICENSE.txt")
        result = output / f"ShodhKosha-Mac-{machine}.dmg"
        subprocess.run(
            ["hdiutil", "create", "-volname", "ShodhKosha", "-srcfolder", str(image_root),
             "-ov", "-format", "UDZO", str(result)],
            check=True,
        )
        shutil.rmtree(image_root)
        return result
    shutil.copy2(ROOT / "LICENSE", output / "dist" / "ShodhKosha" / "LICENSE.txt")
    name = f"ShodhKosha-{platform.system()}-{machine}"
    return Path(shutil.make_archive(str(output / name), "zip", output / "dist", "ShodhKosha"))


if __name__ == "__main__":
    print("Built", build(*(Path(argument).resolve() for argument in sys.argv[1:3])))
