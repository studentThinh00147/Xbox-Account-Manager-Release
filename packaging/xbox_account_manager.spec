from __future__ import annotations

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules
import patchright

project_root = Path(SPECPATH).resolve().parent if "SPECPATH" in globals() else Path.cwd().resolve()
src_dir = project_root / "src"

datas = [
    (
        str(src_dir / "xbox_manager" / "infrastructure" / "db" / "schema.sql"),
        "xbox_manager/infrastructure/db",
    ),
]

patchright_dir = Path(patchright.__file__).parent.resolve()
driver_dir = patchright_dir / "driver"

if driver_dir.exists():
    datas.append((str(driver_dir), "patchright/driver"))

browsers_dir = project_root / "browsers"
if browsers_dir.exists():
    datas.append((str(browsers_dir), "browsers"))

hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "sqlite3",
    "curl_cffi",
    "cryptography",
    "patchright",
    "patchright.async_api",
    "patchright._impl._driver",
    "patchright._impl._transport",
]

hiddenimports += collect_submodules("curl_cffi")
hiddenimports += collect_submodules("cryptography")
hiddenimports += collect_submodules("patchright")

curl_cffi_datas, curl_cffi_binaries, _ = collect_all("curl_cffi")
datas += curl_cffi_datas

a = Analysis(
    [str(src_dir / "xbox_manager" / "__main__.py")],
    pathex=[str(src_dir)],
    binaries=curl_cffi_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "numpy",
        "scipy",
        "pandas",
        "unittest",
        "IPython",
        "jupyter",
        "PIL",
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.Qt3D",
        "PySide6.QtDesigner",
        "PySide6.QtTest",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "PySide6.QtPositioning",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    noarchive=False,
)

pyz = PYZ(
    a.pure,
    a.zipped_data,
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="XboxAccountManager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=["node.exe", "node", "chrome.exe", "chrome"],
    name="XboxAccountManager",
)
