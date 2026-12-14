# PyInstaller recipe for EasyFit Pricing (one-folder build, no console window).
#   Windows: packaging\build.ps1      -> dist\EasyFit Pricing\EasyFit Pricing.exe
#   macOS:   packaging/build_mac.sh   -> dist/EasyFit Pricing.app
# Or directly:
#     python -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging/easyfit.spec

import re
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
APP_NAME = "EasyFit Pricing"
APP_VERSION = re.search(r'^APP_VERSION = "([\d.]+)"', (ROOT / "main.py").read_text(encoding="utf-8"), re.M).group(1)
IS_MAC = sys.platform == "darwin"


def windows_version_info():
    # Only importable on Windows (it needs pefile).
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )

    parts = tuple(int(p) for p in (APP_VERSION.split(".") + ["0"] * 4)[:4])
    return VSVersionInfo(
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
    icon=None if IS_MAC else str(ROOT / "packaging" / "easyfit.ico"),
    version=None if sys.platform != "win32" else windows_version_info(),
    upx=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME, upx=False)

if IS_MAC:
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=str(ROOT / "packaging" / "easyfit.icns"),
        bundle_identifier="com.easyfit.pricing",
        version=APP_VERSION,
        info_plist={
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": APP_VERSION,
            "CFBundleVersion": APP_VERSION,
            "LSApplicationCategoryType": "public.app-category.business",
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
        },
    )
