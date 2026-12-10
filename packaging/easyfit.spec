# PyInstaller recipe for the windowed EasyFit Pricing app (one-folder build).
# Run through packaging\build.ps1, or directly:
#     .venv\Scripts\python -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\easyfit.spec

import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

ROOT = Path(SPECPATH).parent
APP_NAME = "EasyFit Pricing"
APP_VERSION = re.search(r'^APP_VERSION = "([\d.]+)"', (ROOT / "main.py").read_text(encoding="utf-8"), re.M).group(1)
parts = tuple(int(p) for p in (APP_VERSION.split(".") + ["0"] * 4)[:4])

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=parts, prodvers=parts),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "EasyFit"),
            StringStruct("FileDescription", APP_NAME),
            StringStruct("FileVersion", APP_VERSION),
            StringStruct("InternalName", APP_NAME),
            StringStruct("OriginalFilename", f"{APP_NAME}.exe"),
            StringStruct("ProductName", APP_NAME),
            StringStruct("ProductVersion", APP_VERSION),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "web"), "web")],
    excludes=["pytest", "_pytest", "pluggy", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    icon=str(ROOT / "packaging" / "easyfit.ico"),
    version=version_info,
    upx=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME, upx=False)
