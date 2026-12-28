"""Build the downloadable application for the computer this runs on.

    python packaging/build_app.py <output folder>

macOS: ShodhKosha.app in a .dmg. Windows: a .zip with ShodhKosha.exe. Use an
output folder outside OneDrive; the build writes thousands of files.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(Path(__file__).resolve().parent)]

import make_icon  # noqa: E402

from shodhkosha import __version__  # noqa: E402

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


def build(output: Path) -> Path:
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

    machine = {"arm64": "Apple-Silicon", "x86_64": "Intel"}.get(platform.machine(), "x64")
    if sys.platform == "darwin":
        image_root = output / "image"
        shutil.rmtree(image_root, ignore_errors=True)
        image_root.mkdir()
        application = output / "dist" / "ShodhKosha.app"
        subprocess.run(["ditto", str(application), str(image_root / application.name)], check=True)
        (image_root / "Applications").symlink_to("/Applications")
        shutil.copy2(ROOT / "LICENSE", image_root / "LICENSE.txt")
        result = output / f"ShodhKosha-{__version__}-Mac-{machine}.dmg"
        subprocess.run(
            ["hdiutil", "create", "-volname", "ShodhKosha", "-srcfolder", str(image_root),
             "-ov", "-format", "UDZO", str(result)],
            check=True,
        )
        shutil.rmtree(image_root)
        return result
    shutil.copy2(ROOT / "LICENSE", output / "dist" / "ShodhKosha" / "LICENSE.txt")
    name = f"ShodhKosha-{__version__}-{platform.system()}-{machine}"
    return Path(shutil.make_archive(str(output / name), "zip", output / "dist", "ShodhKosha"))


if __name__ == "__main__":
    print("Built", build(Path(sys.argv[1]).resolve()))
