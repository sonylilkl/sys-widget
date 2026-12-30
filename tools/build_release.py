"""Build a portable Windows distribution in isolation and test the packaged executable."""

import hashlib
import importlib.metadata as md
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = "SysWidget"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def copy_notices(output):
    """Ship upstream license files from the exact wheels used in this build."""
    notices = output / "licenses"
    notices.mkdir()
    python_dir = Path(sys.base_prefix)
    shutil.copyfile(python_dir / "LICENSE.txt", notices / "Python.txt")
    shutil.copyfile(ROOT / "assets/fonts/OFL.txt", notices / "JetBrains-Mono-OFL.txt")
    packages = ["Pillow", "psutil"]
    for name in packages:
        dist = md.distribution(name)
        files = [
            p for p in (dist.files or ()) if p.name.lower().startswith(("license", "copying", "notice"))
        ]
        if not files:
            raise RuntimeError(f"No license file in {name}")
        for i, entry in enumerate(files):
            shutil.copyfile(entry.locate(), notices / f"{name}-{dist.version}-{i}.txt")


def version_info():
    parts = tuple(map(int, VERSION.split("."))) + (0,)
    return f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={parts}, prodvers={parts}, mask=63, flags=0,
                      OS=262148, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable('040904B0', [
        StringStruct('FileDescription', '{APP}'),
        StringStruct('ProductName', '{APP}'),
        StringStruct('OriginalFilename', '{APP}.exe'),
        StringStruct('FileVersion', '{VERSION}'),
        StringStruct('ProductVersion', '{VERSION}')
    ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])"""


def main():
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        raise SystemExit("Use 64-bit Python 3.12 on Windows.")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", VERSION):
        raise SystemExit("Invalid VERSION")
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    name = f"{APP}-{VERSION}-windows-x64"
    with tempfile.TemporaryDirectory(prefix="widget-") as work:
        stage = Path(work)
        info = stage / "version.txt"
        info.write_text(version_info(), encoding="utf-8")
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--windowed",
            "--name",
            APP,
            "--noupx",
            "--noconfirm",
            "--log-level",
            "WARN",
            "--icon",
            str(ROOT / "assets" / "app.ico"),
            "--version-file",
            str(info),
            "--specpath",
            work,
            "--workpath",
            str(stage / "work"),
            "--distpath",
            str(stage / "dist"),
            "--add-data",
            str(ROOT / "assets/fonts") + ":assets/fonts",
            "--exclude-module",
            "tkinter",
            str(ROOT / "widget.py"),
        ]
        subprocess.run(cmd, check=True, cwd=ROOT)
        output = stage / "dist" / APP
        for doc in ("LICENSE", "CHANGELOG.md", "VERSION"):
            shutil.copyfile(ROOT / doc, output / doc)
        shutil.copyfile(ROOT / "docs/START.txt", output / "README.txt")
        copy_notices(output)
        archive = stage / (name + ".zip")
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for file in sorted(output.rglob("*")):
                if file.is_file():
                    z.write(file, Path(APP) / file.relative_to(output))
        # Verify the exact ZIP contents at a path with spaces and non-ASCII characters.
        test_dir = stage / "Проверка сборки"
        with zipfile.ZipFile(archive) as z:
            z.extractall(test_dir)
        subprocess.run(
            [test_dir / APP / (APP + ".exe"), "--self-test"],
            check=True,
            timeout=45,
            cwd=test_dir,
            env={**os.environ, "LOCALAPPDATA": str(stage / "state")},
        )
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        shutil.copyfile(archive, release / archive.name)
        (release / (archive.name + ".sha256")).write_text(
            f"{digest}  {archive.name}\n", encoding="ascii", newline="\n"
        )
        print(f"Verified {archive.name}  {digest}")


if __name__ == "__main__":
    main()
