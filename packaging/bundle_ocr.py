"""Copy Tesseract OCR and just the libraries it needs into one movable folder.

The source is a conda-forge environment, made for example with
``micromamba create -p <folder> -c conda-forge tesseract``: its programs find
their libraries relative to themselves and run on older systems too.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"


def _needed_libraries(binary: Path) -> list[str]:
    if IS_WINDOWS:
        import pefile

        with pefile.PE(str(binary), fast_load=True) as image:
            image.parse_data_directories([1, 13])  # imports and delayed imports
            entries = [*getattr(image, "DIRECTORY_ENTRY_IMPORT", []),
                       *getattr(image, "DIRECTORY_ENTRY_DELAY_IMPORT", [])]
            return [entry.dll.decode() for entry in entries]
    listing = subprocess.run(["otool", "-L", str(binary)], check=True, capture_output=True, text=True)
    return re.findall(r"^\s+@(?:rpath|loader_path)/(\S+)", listing.stdout, re.MULTILINE)


def _copy_licenses(environment: Path, sources: set[Path], target: Path) -> None:
    """The licence texts of every package a copied file comes from."""
    wanted = {source.relative_to(environment).as_posix().casefold() for source in sources}
    for record_path in (environment / "conda-meta").glob("*.json"):
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if not wanted.intersection(name.casefold() for name in record["files"]):
            continue
        folder = target / record["name"]
        folder.mkdir(parents=True)
        (folder / "PACKAGE.txt").write_text(
            f"{record['name']} {record['version']}\nLicence: {record.get('license', '')}\n"
            f"{record['url']}\n", encoding="utf-8",
        )
        licenses = Path(record["extracted_package_dir"]) / "info" / "licenses"
        if licenses.is_dir():
            shutil.copytree(licenses, folder, dirs_exist_ok=True)


def bundle(environment: Path, target: Path) -> Path:
    """Returns the path of the copied program."""
    if IS_WINDOWS:
        program = environment / "Library" / "bin" / "tesseract.exe"
        library_folders = [environment / "Library" / "bin", environment]
        data = environment / "Library" / "share" / "tessdata"
        libraries_target = target / "bin"
    else:
        program = environment / "bin" / "tesseract"
        library_folders = [environment / "lib"]
        data = environment / "share" / "tessdata"
        libraries_target = target / "lib"
    (target / "bin").mkdir(parents=True)
    libraries_target.mkdir(exist_ok=True)
    copied_program = target / "bin" / program.name
    shutil.copy2(program, copied_program)

    waiting, seen, sources = [program], set(), {program}
    while waiting:
        for name in _needed_libraries(waiting.pop()):
            if name.casefold() in seen:
                continue
            seen.add(name.casefold())
            source = next((f / name for f in library_folders if (f / name).is_file()), None)
            if source is None:
                continue  # part of the operating system
            shutil.copy2(source, libraries_target / name)  # follows links
            sources |= {source, source.resolve()}
            waiting.append(source)

    (target / "tessdata").mkdir()
    shutil.copy2(data / "eng.traineddata", target / "tessdata")
    _copy_licenses(environment, sources, target / "licenses")
    return copied_program
